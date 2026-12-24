"""Transcription des cours, gratuite.

1. Groq Whisper, par LiteLLM (modèle logique « studoo-transcription ») : quelques secondes par tranche de 5 min,
   mais ≈ 2 h de son par jour pour tout le site (offre gratuite) ;
2. secours : Whisper « small » sur le processeur du serveur de tâches (STUDOO_WHISPER_URL) : rien ne sort du serveur.

Whisper écrit les paroles mais ne sait PAS qui parle : `speaker` reste vide, on n'invente pas de « Professeur ».
L'audio est envoyé en mémoire puis oublié : rien n'est écrit sur disque ni conservé.
"""
import hashlib
import hmac
import logging
import re

import httpx

from ..config import get_settings
from . import litellm
from .litellm import AIError

log = logging.getLogger("studoo.speech")

# Le nom du fichier doit porter la bonne extension : Groq s'en sert pour reconnaître le format.
EXTENSIONS = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "mp4", "audio/mpeg": "mp3", "audio/wav": "wav"}
PARAGRAPH_CHARS = 600
# Phrases que Whisper « entend » dans un silence (génériques de sous-titres appris pendant son entraînement).
GHOSTS = re.compile(r"sous-titr\w* (réalisés|par|fr)|amara\.org|merci d'avoir regardé|abonnez-vous", re.I)

BAD_AUDIO = "Le son envoyé est illisible (enregistrement vide, trop court ou format non reconnu)."
SATURATED = "La transcription gratuite est saturée"


def whisper_token(job_secret: str) -> str:
    """Mot de passe entre l'API et le Whisper local, dérivé de JOB_SECRET (déjà partagé) : pas de secret de plus."""
    return hmac.new(job_secret.encode(), b"studoo-whisper", hashlib.sha256).hexdigest()


def to_segments(parts: list[dict]) -> list[dict]:
    """Phrases de Whisper → paragraphes lisibles, sans les phrases inventées pendant les silences."""
    out, last_end = [], 0.0
    for p in parts:
        text = str(p.get("text") or "").strip()
        silent = float(p.get("no_speech_prob") or 0) > 0.6 and float(p.get("avg_logprob") or 0) < -0.7
        if not text or silent or (GHOSTS.search(text) and len(text) < 90):
            continue
        start = float(p.get("start") or 0)
        if out and start - last_end < 2 and len(out[-1]["text"]) < PARAGRAPH_CHARS:
            out[-1]["text"] += " " + text
        else:
            out.append({"speaker": "", "text": text})
        last_end = float(p.get("end") or start)
    return out


def _result(data: dict) -> dict:
    parts = data.get("segments")
    if parts is None:  # réponse sans découpage : tout le texte d'un bloc
        parts = [{"text": data.get("text")}]
    duration = data.get("duration") or max((float(p.get("end") or 0) for p in parts), default=0)
    return {"language": "fr", "segments": to_segments(parts), "duration": float(duration)}


async def _groq(audio: bytes, mime: str, backup: bool) -> dict:
    s = get_settings()
    # Avec un secours : un seul essai court si LiteLLM se tait, pour finir avant les 5 min où le navigateur abandonne.
    limits = {"patience": 8, "timeout": 45, "network_tries": 1} if backup else {"patience": 20}
    res = await litellm.post("/audio/transcriptions", what=SATURATED, **limits,
                             files={"file": (f"cours.{EXTENSIONS[mime]}", audio, mime)},
                             data={"model": s.studoo_transcription_model, "language": "fr", "temperature": "0",
                                   "response_format": "verbose_json"})
    if res.status_code != 200:
        log.warning("Transcription refusée : HTTP %s", res.status_code)  # jamais le contenu
        raise AIError("bad_audio", BAD_AUDIO, 422)
    try:
        return _result(res.json())
    except (AttributeError, TypeError, ValueError):
        raise AIError("stt_error", "Réponse de la transcription illisible. Réessaie.", 502, 5) from None


async def _local(audio: bytes, mime: str) -> dict:
    s = get_settings()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(280, connect=5)) as client:
            res = await client.post(s.studoo_whisper_url.rstrip("/") + "/transcribe", content=audio, headers={
                "Authorization": f"Bearer {whisper_token(s.job_secret)}", "Content-Type": mime})
    except httpx.HTTPError as exc:
        log.warning("Whisper local injoignable (%s)", type(exc).__name__)
        raise AIError("stt_unreachable", "Le service de transcription ne répond pas. Réessaie dans un instant.", 502, 30) from None
    if res.status_code == 200:
        return _result(res.json())
    log.warning("Whisper local : HTTP %s", res.status_code)
    if res.status_code == 503:  # une seule transcription à la fois sur le processeur
        raise litellm.saturated(litellm.retry_after(res) or 60, SATURATED)
    if res.status_code == 422:
        raise AIError("bad_audio", BAD_AUDIO, 422)
    raise AIError("stt_error", "Le service de transcription a rencontré une erreur. Réessaie.", 502, 30)


async def transcribe(audio: bytes, mime: str) -> dict:
    """Renvoie {"language", "segments", "duration"} ; lève une AIError au message clair sinon."""
    backup = bool(get_settings().studoo_whisper_url)
    try:
        if mime not in EXTENSIONS:  # AAC brut : Groq ne le lit pas, le Whisper local oui
            raise AIError("bad_audio", BAD_AUDIO, 422)
        return await _groq(audio, mime, backup)
    except AIError as exc:
        if backup:
            log.info("Transcription : passage au Whisper local (%s)", exc.code)
            return await _local(audio, mime)
        if exc.code == "ai_unconfigured":
            raise AIError("stt_unconfigured", "La transcription n'est pas encore configurée sur ce site.", 503) from None
        if exc.code == "ai_unreachable":
            raise AIError("stt_unreachable", "Le service de transcription ne répond pas. Réessaie dans un instant.", 502, 30) from None
        raise
