"""
Configuration centralisee de l'agent.

Toutes les valeurs sont lues depuis l'environnement (fichier .env), avec des
valeurs par defaut raisonnables. Aucun secret n'est code en dur dans le projet.
Voir .env.example pour la liste complete des variables.
"""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def _get(name: str, default: str = "") -> str:
    return os.getenv(name, default)


def _get_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    try:
        return int(raw) if raw not in (None, "") else default
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    # --- LLM ---
    mistral_api_key: str = _get("MISTRAL_API_KEY")
    mistral_model: str = _get("MISTRAL_MODEL", "mistral-large-latest")

    # --- Boucle de surveillance ---
    poll_interval_seconds: int = _get_int("POLL_INTERVAL_SECONDS", 60)
    gmail_window_days: int = _get_int("GMAIL_QUERY_WINDOW_DAYS", 30)

    # --- Filtres des e-mails surveilles (specifiques a votre plateforme) ---
    # Laisser vide desactive le filtre correspondant.
    source_sender: str = _get("SOURCE_SENDER")
    subject_filter: str = _get("SUBJECT_FILTER")

    # --- Google Calendar ---
    # Soit un identifiant d'agenda explicite, soit la resolution par nom.
    calendar_id: str = _get("GOOGLE_CALENDAR_ID")
    calendar_summary: str = _get("GOOGLE_CALENDAR_SUMMARY", "Plannings")

    # --- Gmail ---
    processed_label: str = _get("GMAIL_PROCESSED_LABEL", "processed/created")

    # --- Evenements crees ---
    event_title: str = _get("EVENT_TITLE", "Planning")

    # --- Divers ---
    timezone: str = _get("TIMEZONE", "Europe/Paris")

    # --- Chemins des secrets OAuth (non versionnes) ---
    google_credentials_path: str = _get("GOOGLE_CREDENTIALS_PATH", "credentials.json")
    gmail_token_path: str = _get("GMAIL_TOKEN_PATH", "token_gmail.json")
    calendar_token_path: str = _get("CALENDAR_TOKEN_PATH", "token_calendar.json")

    @property
    def calendar_summary_or_id(self) -> str:
        return self.calendar_id or self.calendar_summary


settings = Settings()
