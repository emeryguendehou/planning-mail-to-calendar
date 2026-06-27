# Planning e-mail vers Google Calendar

Agent Python qui surveille une boite Gmail, extrait les plannings recus par e-mail a l'aide d'un modele de langage, et cree automatiquement les creneaux correspondants dans Google Calendar.

## Description

De nombreuses plateformes RH et CRM de gestion de plannings envoient les horaires de travail par e-mail, sous une forme difficile a reporter manuellement dans un agenda. Cet agent automatise entierement la chaine : il lit les e-mails de planning, en extrait les jours et horaires grace a un modele de langage, puis insere les evenements dans un agenda Google Calendar tout en evitant les doublons.

Le projet est concu pour etre **generique** : l'expediteur surveille, le filtre d'objet, le nom de l'agenda et le titre des evenements sont configurables. Il peut donc fonctionner avec n'importe quelle plateforme qui diffuse des plannings par e-mail, et pas seulement avec un fournisseur particulier.

## Fonctionnalites

- Surveillance continue d'une boite Gmail a intervalle configurable.
- Filtrage des e-mails par expediteur, objet et fenetre temporelle.
- Extraction structuree des creneaux (jour, date, heures) via un modele de langage, avec gestion des jours de repos.
- Creation automatique des evenements dans Google Calendar.
- Deduplication robuste : chaque creneau porte une cle unique stockee dans les proprietes privees de l'evenement, ce qui evite les insertions multiples.
- Marquage des e-mails traites via un label Gmail dedie.
- Configuration entierement externalisee : aucun secret n'est code en dur.

## Fonctionnement

1. **Lecture** : l'agent interroge Gmail periodiquement et selectionne les e-mails correspondant aux filtres configures (expediteur, objet, anciennete).
2. **Extraction** : le corps de chaque e-mail (texte et HTML) est decode puis transmis a un modele de langage qui renvoie un JSON structure (jours travailles et creneaux horaires), en ignorant les journees de repos.
3. **Creation** : pour chaque creneau, l'agent calcule la date complete, puis cree l'evenement dans l'agenda cible. Une cle de deduplication empeche la creation de doublons.
4. **Marquage** : l'e-mail traite recoit un label Gmail afin d'eviter tout retraitement.
5. **Boucle** : l'agent tourne en continu et affiche en console le nombre d'evenements crees, ignores et dupliques a chaque cycle.

## Perimetre

Ce depot contient l'agent complet : le script principal ([planning_agent.py](planning_agent.py)), la configuration centralisee ([config.py](config.py)) et les fichiers d'exemple necessaires a la mise en route. L'extraction repose sur l'API Mistral via LangChain ; l'integration Google s'appuie sur Gmail et Google Calendar. La mise en place d'un projet Google Cloud et l'obtention des identifiants OAuth restent a la charge de l'utilisateur (voir Configuration).

## Stack technique

| Domaine | Outils / Librairies |
|---|---|
| Extraction (LLM) | Mistral via `langchain-mistralai` |
| Integration Google | `google-api-python-client`, `google-auth`, `google-auth-oauthlib` |
| Modelisation | `pydantic` |
| Configuration | `python-dotenv` |
| Fuseaux horaires | `pytz` |

## Installation

Prerequis : Python 3.12 ou superieur.

```bash
git clone <url-du-depot>
cd planning-mail-to-calendar

python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
```

## Configuration

### 1. Variables d'environnement

Copier le modele puis renseigner vos valeurs :

```bash
cp .env.example .env
```

Les principales variables :

| Variable | Role |
|---|---|
| `MISTRAL_API_KEY` | Cle d'API du modele de langage |
| `SOURCE_SENDER` | Adresse de l'expediteur des plannings |
| `SUBJECT_FILTER` | Fragment d'objet identifiant les e-mails de planning |
| `GOOGLE_CALENDAR_SUMMARY` | Nom de l'agenda cible (ou `GOOGLE_CALENDAR_ID`) |
| `EVENT_TITLE` | Titre des evenements crees |
| `POLL_INTERVAL_SECONDS` | Frequence de verification (secondes) |
| `TIMEZONE` | Fuseau horaire IANA (ex. `Europe/Paris`) |

La liste complete et commentee figure dans [.env.example](.env.example).

### 2. Identifiants Google OAuth

1. Creer un projet sur [Google Cloud Console](https://console.cloud.google.com/).
2. Activer les API **Gmail** et **Google Calendar**.
3. Creer des identifiants OAuth de type **Application de bureau**.
4. Telecharger le fichier JSON et l'enregistrer sous `credentials.json` a la racine du projet (voir [credentials.example.json](credentials.example.json) pour le format attendu).

Au premier lancement, l'agent ouvre une fenetre de consentement Google, puis stocke localement les jetons (`token_gmail.json`, `token_calendar.json`). Ces fichiers, comme `.env` et `credentials.json`, sont ignores par Git et ne doivent jamais etre partages.

## Utilisation

```bash
python planning_agent.py
```

L'agent affiche son etat a chaque cycle :

```
Initialisation...
Surveillance active -> Agenda: Plannings (xxxxx@group.calendar.google.com) | Intervalle: 60s
[2026-01-01T09:00:00+01:00] Crees: 5 | Ignores: 0 | Doublons: 0
```

### Exemple de donnees extraites

A partir d'un e-mail de planning, le modele produit une structure de ce type (donnees fictives) :

```json
{
  "items": [
    {
      "day": "Lundi",
      "day_month": "06/01",
      "slots": [{ "start": "09:00", "end": "17:00" }],
      "raw_line": "Lundi 06/01 : 09:00-17:00"
    },
    {
      "day": "Mardi",
      "day_month": "07/01",
      "slots": [{ "start": "11:30", "end": "20:00" }],
      "raw_line": "Mardi 07/01 : 11:30-20:00"
    }
  ]
}
```

Chaque creneau devient un evenement Google Calendar dedie.

## Licence

Distribue sous licence MIT. Voir [LICENSE](LICENSE).
