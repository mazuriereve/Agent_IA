"""Configuration centrale. À importer EN PREMIER (charge le .env avant tout le reste)."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(override=True)

API_URL = os.getenv("EXAM_API_URL", "https://i2lexam2027.cleverapps.io")
STUDENT = os.getenv("EXAM_STUDENT", "")



# numéros de questions à traiter, séparés par des virgules (ex: "1,2,3")
QUESTIONS = [q.strip() for q in os.getenv("EXAM_QUESTIONS", "1").split(",") if q.strip()]
# Par défaut : envoi AUTOMATIQUE des réponses.
# HITL=1            -> relecture humaine avant l'envoi pour TOUTES les questions
# HITL_QUESTIONS=6,12 -> relecture humaine seulement pour ces numéros
# (en plus, le modèle peut te passer la main lui-même avec l'outil laisser_humain_repondre)
HITL_ALL = os.getenv("HITL", "0") == "1"
HITL_QUESTIONS = {q.strip() for q in os.getenv("HITL_QUESTIONS", "").split(",") if q.strip()}
# Tests locaux : question lue dans un fichier JSON, et aucun envoi au serveur si DRY_RUN=1
LOCAL_QUESTION = os.getenv("LOCAL_QUESTION", "")
DRY_RUN = os.getenv("DRY_RUN", "0") == "1"
MLFLOW_URI = os.getenv("MLFLOW_URI", "")
MLFLOW_EXPERIMENT = os.getenv("MLFLOW_EXPERIMENT", "mazurier-eve")
DOWNLOADS = Path(os.getenv("TP_DOWNLOADS", "telechargements")).resolve()


def require_student() -> None:
    if not STUDENT:
        raise RuntimeError("EXAM_STUDENT est vide : renseigne-le dans le fichier .env")