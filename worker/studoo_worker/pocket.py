"""Voix principales : pilote le processus Pocket TTS (pocket_server.py), gardé en vie d'une tâche à l'autre.

Une seule phrase à la fois (une seule tâche à la fois dans le worker). Processus bloqué = tué après POCKET_TIMEOUT,
puis relancé à la phrase suivante.
"""
import json
import logging
import os
import subprocess
import threading
from contextlib import suppress
from pathlib import Path

import numpy as np

from . import settings, tts

log = logging.getLogger(__name__)
SERVER = Path(__file__).with_name("pocket_server.py")
LOAD_TIMEOUT = 180
# Rien d'autre n'est transmis : ni jeton Hugging Face, ni JOB_SECRET, ni adresse de la base.
KEPT_ENV = {"PATH", "HOME", "LANG", "TMPDIR", "HF_HOME", "SYSTEMROOT", "USERPROFILE", "TEMP"}
_proc: subprocess.Popen | None = None


class PocketError(Exception):
    """Pocket ne peut pas dire cette phrase. Le message ne contient jamais le texte."""


def stop() -> None:
    global _proc
    proc, _proc = _proc, None
    if proc:
        proc.kill()
        proc.wait()
        for pipe in (proc.stdin, proc.stdout):
            with suppress(OSError):  # tuyau déjà cassé : fermer relance l'erreur sous Linux
                pipe.close()


def _answer(timeout: float) -> tuple[dict, bytes]:
    proc = _proc
    timer = threading.Timer(timeout, proc.kill)  # tué = fin de lecture ci-dessous, jamais d'attente sans fin
    timer.start()
    try:
        head = json.loads(proc.stdout.readline() or b"{}")
        size = 4 * head.get("samples", 0)
        data = proc.stdout.read(size)
    except ValueError:
        head, size, data = {}, 0, b""
    finally:
        timer.cancel()
    if not head or len(data) < size:
        stop()
        raise PocketError("processus arrêté ou bloqué")
    return head, data


def _start() -> dict:
    global _proc
    env = {k: v for k, v in os.environ.items() if k.upper() in KEPT_ENV}
    try:
        _proc = subprocess.Popen([settings.POCKET_PYTHON, "-I", str(SERVER), "serve", settings.POCKET_MODEL, str(settings.POCKET_THREADS)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, env={**env, "HF_HUB_OFFLINE": "1"})
    except OSError as exc:
        raise PocketError(f"Pocket non installé ({type(exc).__name__})") from None
    head, _ = _answer(LOAD_TIMEOUT)
    if head.get("rate") != tts.RATE:
        stop()
        raise PocketError(f"modèle non chargé ({head.get('error', 'fréquence inattendue')})")
    log.info("Pocket TTS prêt")
    return head


def say(text: str, who: str) -> np.ndarray:
    """Une phrase → son (float32, 24 kHz)."""
    if not _proc:
        _start()
    try:
        _proc.stdin.write(json.dumps({"voice": str(settings.POCKET_VOICES[who]), "text": text}).encode() + b"\n")
        _proc.stdin.flush()
    except OSError:
        stop()
        raise PocketError("processus arrêté") from None
    head, data = _answer(settings.POCKET_TIMEOUT)
    if "error" in head:
        raise PocketError(f"phrase refusée ({head['error']})")
    return np.frombuffer(data, dtype="<f4")


def check_ready(speakers: set[str]) -> None:
    """Lève PocketError si Pocket est coupé ou si l'état d'une voix demandée n'est pas lisible."""
    if not settings.POCKET_ENABLED:
        raise PocketError("désactivé (POCKET_ENABLED)")
    for who in sorted(speakers):
        if not os.access(settings.POCKET_VOICES[who], os.R_OK):
            raise PocketError(f"état de voix absent ou illisible (POCKET_VOICE_{who})")
