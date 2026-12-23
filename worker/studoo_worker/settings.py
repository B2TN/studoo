"""Réglages du worker (variables d'environnement du serveur de tâches)."""
import os
from pathlib import Path

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./studoo-dev.db")
JOB_SECRET = os.environ.get("JOB_SECRET", "dev-job-secret-change-me-dev-job-secret")
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
APP_URL = os.environ.get("APP_URL", "https://studoo-app.vercel.app").rstrip("/")

# Suivi des erreurs (Sentry, facultatif) : même règle que l'API, rien de personnel n'est envoyé.
SENTRY_DSN = os.environ.get("SENTRY_DSN", "")

# Notifications
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY", "")  # format PEM ou base64url
VAPID_SUBJECT = os.environ.get("VAPID_SUBJECT", "https://studoo-app.vercel.app/contact")
BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "")  # e-mail de secours (facultatif)
MAIL_FROM = os.environ.get("MAIL_FROM", "")

# Écriture et lecture des photos : LiteLLM, réglé par LITELLM_BASE_URL, LITELLM_API_KEY, STUDOO_TEXT_MODEL et
# STUDOO_VISION_MODEL (lus par studoo.config, partagé avec l'API).
# Gemini : uniquement avec la clé personnelle d'un élève qui l'a choisi pour ce type de génération.
GEMINI_TEXT_MODEL = os.environ.get("GEMINI_TEXT_MODEL", "gemini-flash-latest")
GEMINI_TTS_MODEL = os.environ.get("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models"

# Modèles open source (téléchargés au premier usage, gardés dans MODELS_DIR)
MODELS_DIR = Path(os.environ.get("MODELS_DIR", "/models"))
OCR_MODEL = os.environ.get("OCR_MODEL", "Qwen/Qwen3-VL-2B-Instruct")
THREADS = int(os.environ.get("THREADS", str(os.cpu_count() or 2)))

# Whisper local (secours de transcription, appelé par l'API) : port du service privé ; 0 = désactivé
WHISPER_PORT = int(os.environ.get("WHISPER_PORT", "8010"))
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "small")

# File d'attente
MAX_ATTEMPTS = int(os.environ.get("MAX_ATTEMPTS", "3"))
LOCK_MINUTES = int(os.environ.get("LOCK_MINUTES", "30"))
KEEP_FAILED_HOURS = int(os.environ.get("KEEP_FAILED_HOURS", "24"))
