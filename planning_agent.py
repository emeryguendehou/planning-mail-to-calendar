"""
Agent de synchronisation Planning e-mail -> Google Calendar.

Cet agent surveille une boite Gmail, repere les e-mails de planning envoyes
par une plateforme RH / CRM de gestion de plannings, en extrait les creneaux
horaires a l'aide d'un modele de langage (LLM), puis cree automatiquement les
evenements correspondants dans un agenda Google Calendar.

L'agent est concu pour etre generique : l'expediteur surveille, le filtre
d'objet, le nom de l'agenda, le titre des evenements et les autres parametres
sont entierement configurables via des variables d'environnement. Il peut donc
fonctionner avec n'importe quelle plateforme qui envoie des plannings par
e-mail, et pas seulement avec un fournisseur particulier.

Aucun secret n'est code en dur : voir le fichier .env.example.
"""

import base64
import hashlib
import sys
import time
from datetime import datetime, timedelta
from typing import Dict, List, Tuple

import pytz
from dotenv import load_dotenv

# APIs Google
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request

# Extraction structuree via LLM (LangChain + Mistral)
from pydantic import BaseModel, Field
from langchain_mistralai.chat_models import ChatMistralAI

from config import settings

load_dotenv()

TZ = pytz.timezone(settings.timezone)

# Perimetres OAuth demandes a Google.
GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
]
CAL_SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.readonly",
]


# --------------------------------------------------------------------------- #
# Authentification OAuth (avec refresh token hors-ligne)
# --------------------------------------------------------------------------- #
def build_service(scopes: List[str], token_path: str, api_name: str, api_version: str):
    """Construit un client d'API Google authentifie.

    Reutilise le token stocke s'il existe, le rafraichit s'il est expire, ou
    lance le flux d'autorisation interactif au premier lancement. Le jeton de
    rafraichissement obtenu est persiste afin que l'agent puisse tourner en
    continu sans nouvelle authentification.
    """
    creds = None
    try:
        creds = Credentials.from_authorized_user_file(token_path, scopes)
    except (FileNotFoundError, ValueError):
        creds = None

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                settings.google_credentials_path, scopes
            )
            # Force l'obtention d'un refresh_token durable (consentement explicite).
            creds = flow.run_local_server(
                port=0, access_type="offline", prompt="consent"
            )
        with open(token_path, "w", encoding="utf-8") as f:
            f.write(creds.to_json())

    return build(api_name, api_version, credentials=creds)


def gmail_service():
    return build_service(GMAIL_SCOPES, settings.gmail_token_path, "gmail", "v1")


def calendar_service():
    return build_service(CAL_SCOPES, settings.calendar_token_path, "calendar", "v3")


# --------------------------------------------------------------------------- #
# Utilitaires Gmail
# --------------------------------------------------------------------------- #
def ensure_label_exists(gmail, label_name: str) -> str:
    """Retourne l'identifiant du label Gmail, en le creant si necessaire."""
    labels = gmail.users().labels().list(userId="me").execute().get("labels", [])
    for lbl in labels:
        if lbl["name"] == label_name:
            return lbl["id"]
    created = (
        gmail.users()
        .labels()
        .create(
            userId="me",
            body={
                "name": label_name,
                "labelListVisibility": "labelShow",
                "messageListVisibility": "show",
            },
        )
        .execute()
    )
    return created["id"]


def build_query() -> str:
    """Construit la requete de recherche Gmail a partir de la configuration."""
    parts = [f"newer_than:{settings.gmail_window_days}d"]
    if settings.source_sender:
        parts.append(f"from:{settings.source_sender}")
    if settings.subject_filter:
        parts.append(f'subject:"{settings.subject_filter}"')
    return " ".join(parts)


def list_matching_message_ids(gmail) -> List[str]:
    res = (
        gmail.users()
        .messages()
        .list(userId="me", q=build_query(), maxResults=50)
        .execute()
    )
    return [m["id"] for m in res.get("messages", [])]


def get_message(gmail, msg_id: str) -> Dict:
    return (
        gmail.users().messages().get(userId="me", id=msg_id, format="full").execute()
    )


def decode_b64(data: str) -> str:
    return base64.urlsafe_b64decode(data.encode("utf-8")).decode(
        "utf-8", errors="ignore"
    )


def get_subject_body(msg: Dict) -> Tuple[str, str]:
    """Extrait l'objet et le corps (texte + HTML decodes) d'un message Gmail."""
    headers = {
        h["name"].lower(): h["value"] for h in msg["payload"].get("headers", [])
    }
    subject = headers.get("subject", "")
    parts: List[str] = []

    def walk(part: Dict) -> None:
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if data and ("text/plain" in mime or "text/html" in mime):
            parts.append(decode_b64(data))
        for child in part.get("parts", []) or []:
            walk(child)

    walk(msg["payload"])
    return subject, "\n\n".join(parts)


def add_label(gmail, msg_id: str, label_id: str) -> None:
    gmail.users().messages().modify(
        userId="me", id=msg_id, body={"addLabelIds": [label_id], "removeLabelIds": []}
    ).execute()


# --------------------------------------------------------------------------- #
# Extraction des creneaux via LLM
# --------------------------------------------------------------------------- #
class Slot(BaseModel):
    start: str = Field(..., description="Heure de debut au format HH:MM")
    end: str = Field(..., description="Heure de fin au format HH:MM")


class DayPlan(BaseModel):
    day: str = Field(..., description="Nom du jour (Lundi..Dimanche)")
    day_month: str = Field(..., description="Date au format JJ/MM")
    slots: List[Slot]
    raw_line: str = Field(..., description="Ligne brute d'origine, pour reference")


class Extraction(BaseModel):
    items: List[DayPlan]


SYSTEM_PROMPT = (
    "Tu es un agent d'extraction de plannings. "
    "Retourne STRICTEMENT un JSON conforme au schema demande. "
    "Ignore toute journee marquee comme repos (par exemple 'R' seul). "
    "Les heures sont au format HH:MM et la date au format JJ/MM."
)


def llm_extract(subject: str, body: str) -> List[Dict]:
    """Demande au LLM d'extraire les jours travailles et leurs creneaux."""
    llm = ChatMistralAI(
        api_key=settings.mistral_api_key,
        model=settings.mistral_model,
        temperature=0.0,
    )
    content = (
        f"{SYSTEM_PROMPT}\n\n"
        f"Objet:\n{subject}\n\n"
        f"Corps:\n{body}\n\n"
        "Reponds avec: { items: [ { day, day_month, slots: [{start,end}], raw_line } ] }"
    )
    structured = llm.with_structured_output(Extraction)
    result: Extraction = structured.invoke(content)
    return [item.model_dump() for item in result.items]


# --------------------------------------------------------------------------- #
# Utilitaires Google Calendar
# --------------------------------------------------------------------------- #
def find_calendar_id_by_summary(calendar, wanted_summary: str) -> str:
    """Recherche l'identifiant d'un agenda par son nom affiche."""
    page_token = None
    wanted_lower = wanted_summary.lower()
    while True:
        feed = calendar.calendarList().list(pageToken=page_token).execute()
        for cal in feed.get("items", []):
            if cal.get("summary", "").lower() == wanted_lower:
                return cal["id"]
        page_token = feed.get("nextPageToken")
        if not page_token:
            break
    raise RuntimeError(f"Agenda introuvable: {wanted_summary}")


def get_calendar_id(calendar) -> str:
    """Retourne l'ID d'agenda configure, sinon le resout par son nom."""
    if settings.calendar_id:
        return settings.calendar_id
    return find_calendar_id_by_summary(calendar, settings.calendar_summary)


def this_or_next_year(day_month: str) -> int:
    """Devine l'annee d'un JJ/MM : l'annee en cours, ou la suivante si la date
    est deja passee (les plannings concernent toujours le futur proche)."""
    now = datetime.now(TZ)
    d, m = map(int, day_month.split("/"))
    candidate = TZ.localize(datetime(now.year, m, d))
    return now.year + 1 if candidate < (now - timedelta(days=1)) else now.year


def to_iso(dt: datetime) -> str:
    return dt.astimezone(TZ).isoformat()


def dedupe_key(source_message_id: str, start_iso: str, end_iso: str) -> str:
    """Cle stable identifiant un creneau (message source + bornes horaires)."""
    raw = f"{source_message_id}|{start_iso}|{end_iso}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def ensure_event(
    calendar,
    calendar_id: str,
    summary: str,
    description: str,
    start_iso: str,
    end_iso: str,
    key: str,
) -> bool:
    """Cree l'evenement s'il n'existe pas deja. Retourne True si cree."""
    existing = (
        calendar.events()
        .list(
            calendarId=calendar_id,
            privateExtendedProperty=f"dedupe_key={key}",
            maxResults=1,
            singleEvents=True,
        )
        .execute()
        .get("items", [])
    )
    if existing:
        return False

    body = {
        "summary": summary,
        "description": description,
        "start": {"dateTime": start_iso, "timeZone": settings.timezone},
        "end": {"dateTime": end_iso, "timeZone": settings.timezone},
        "extendedProperties": {"private": {"dedupe_key": key}},
    }
    calendar.events().insert(calendarId=calendar_id, body=body).execute()
    return True


# --------------------------------------------------------------------------- #
# Traitement d'un message
# --------------------------------------------------------------------------- #
def process_message(
    gmail, calendar, calendar_id: str, msg_id: str, label_id: str
) -> Dict:
    """Analyse un e-mail et cree les evenements correspondants."""
    msg = get_message(gmail, msg_id)
    subject, body = get_subject_body(msg)

    if settings.subject_filter and settings.subject_filter.lower() not in subject.lower():
        return {"created": 0, "ignored": 1, "duplicates": 0, "reason": "subject_mismatch"}

    plans = llm_extract(subject, body)
    if not plans:
        return {"created": 0, "ignored": 1, "duplicates": 0, "reason": "no_extraction"}

    created = duplicates = 0
    for item in plans:
        year = this_or_next_year(item["day_month"])
        d, m = map(int, item["day_month"].split("/"))
        for slot in item["slots"]:
            sh, sm = map(int, slot["start"].split(":"))
            eh, em = map(int, slot["end"].split(":"))

            start_dt = TZ.localize(datetime(year, m, d, sh, sm))
            if eh == 0 and em == 0:
                # 00:00 en fin de creneau = minuit du lendemain.
                end_dt = TZ.localize(datetime(year, m, d, 0, 0)) + timedelta(days=1)
            else:
                end_dt = TZ.localize(datetime(year, m, d, eh, em))

            start_iso = to_iso(start_dt)
            end_iso = to_iso(end_dt)
            key = dedupe_key(msg_id, start_iso, end_iso)

            if ensure_event(
                calendar,
                calendar_id,
                settings.event_title,
                item["raw_line"],
                start_iso,
                end_iso,
                key,
            ):
                created += 1
            else:
                duplicates += 1

    # Marque le message comme traite.
    try:
        add_label(gmail, msg_id, label_id)
    except Exception as exc:  # pragma: no cover - non bloquant
        print("Avertissement: impossible d'ajouter le label:", repr(exc))

    return {"created": created, "ignored": 0, "duplicates": duplicates}


# --------------------------------------------------------------------------- #
# Boucle principale
# --------------------------------------------------------------------------- #
def run_forever() -> None:
    print("Initialisation...")
    gmail = gmail_service()
    calendar = calendar_service()
    calendar_id = get_calendar_id(calendar)
    label_id = ensure_label_exists(gmail, settings.processed_label)
    seen = set()

    print(
        f"Surveillance active -> Agenda: {settings.calendar_summary} ({calendar_id}) "
        f"| Intervalle: {settings.poll_interval_seconds}s"
    )
    while True:
        try:
            ids = list_matching_message_ids(gmail)
            stats = {"created": 0, "ignored": 0, "duplicates": 0}
            for mid in ids:
                if mid in seen:
                    continue
                res = process_message(gmail, calendar, calendar_id, mid, label_id)
                for k in stats:
                    stats[k] += res.get(k, 0)
                seen.add(mid)

            print(
                f"[{datetime.now(TZ).isoformat()}] "
                f"Crees: {stats['created']} | "
                f"Ignores: {stats['ignored']} | "
                f"Doublons: {stats['duplicates']}"
            )
        except KeyboardInterrupt:
            print("Arret demande.")
            sys.exit(0)
        except Exception as exc:
            print("Erreur:", repr(exc))

        time.sleep(settings.poll_interval_seconds)


if __name__ == "__main__":
    if not settings.mistral_api_key:
        print("Erreur: MISTRAL_API_KEY manquant dans le fichier .env")
        sys.exit(1)
    run_forever()
