"""Phrases déjà lues, gardées le temps d'une tâche : après une coupure, la voix reprend où elle en était.

Promesse de la page « Données personnelles » : contenu chiffré, effacé à la fin de la tâche (24 h au plus après un échec).
"""
import hashlib
import hmac
import json
import logging
import shutil
import time

import numpy as np

from studoo.jobcrypto import open_bytes, seal_bytes

from . import settings

log = logging.getLogger(__name__)


def _folder():
    return settings.MODELS_DIR / "voice-cache"


def _path(job_id: str, text: str, who: str):
    voice = settings.POCKET_VOICES[who]
    stat = voice.stat()
    key = json.dumps([text, str(voice), stat.st_size, stat.st_mtime_ns, settings.POCKET_MODEL])
    # Empreinte à clé : le nom du fichier ne permet pas de deviner le texte.
    return _folder() / job_id / (hmac.new(settings.JOB_SECRET.encode(), key.encode(), hashlib.sha256).hexdigest() + ".voix")


def get(job_id: str, text: str, who: str) -> np.ndarray | None:
    if not job_id:
        return None
    try:
        data = open_bytes(settings.JOB_SECRET, _path(job_id, text, who).read_bytes())
    except OSError:
        return None
    return None if data is None else np.frombuffer(data, dtype="<i2").astype(np.float32) / 32767


def put(job_id: str, text: str, who: str, audio: np.ndarray) -> None:
    if not job_id:
        return
    try:
        path = _path(job_id, text, who)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        tmp.write_bytes(seal_bytes(settings.JOB_SECRET, (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()))
        tmp.replace(path)
    except OSError as exc:  # disque plein : la voix continue, seule la reprise est perdue
        log.warning("Cache des voix indisponible (%s)", type(exc).__name__)


def forget(job_id: str) -> None:
    if job_id:
        shutil.rmtree(_folder() / job_id, ignore_errors=True)


def purge(max_age: float) -> None:
    for folder in _folder().glob("*"):
        if time.time() - folder.stat().st_mtime > max_age:
            shutil.rmtree(folder, ignore_errors=True)
