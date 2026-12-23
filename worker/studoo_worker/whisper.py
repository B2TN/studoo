"""Whisper local : contrôle des voix (listen), et secours de transcription par un petit service HTTP privé, joignable seulement par l'API Studoo.

    POST /transcribe   audio brut dans le corps → {"duration", "segments"}   (mot de passe dérivé de JOB_SECRET)
    GET  /health       200 si la boucle du serveur de tâches est vivante (HEALTHCHECK Docker)

Une seule transcription à la fois (processeur partagé avec les voix). L'audio reste en mémoire, puis est oublié.
"""
import hmac
import json
import logging
import threading
import time
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO

from studoo.services.speech import whisper_token

from . import settings, tts

log = logging.getLogger("studoo.whisper")
MAX_BYTES = 5 * 1024 * 1024
BUSY_RETRY = 60
SHORT_WAIT = 15   # le contrôle des voix occupe Whisper quelques secondes à la fois : l'API patiente au lieu d'échouer
LONG_WAIT = 300
DEAD_AFTER = 900  # la boucle principale donne signe de vie au moins toutes les 5 min (voir __main__)
_one_at_a_time = threading.Lock()
alive_at = time.monotonic()


def beat() -> None:
    global alive_at
    alive_at = time.monotonic()


@lru_cache(maxsize=1)
def _model():
    from faster_whisper import WhisperModel
    return WhisperModel(settings.WHISPER_MODEL, device="cpu", compute_type="int8", cpu_threads=settings.THREADS,
                        download_root=str(settings.MODELS_DIR / "whisper"))


def transcribe(audio: bytes) -> dict:
    segments, info = _model().transcribe(BytesIO(audio), language="fr", beam_size=1, vad_filter=True)
    return {"duration": info.duration, "segments": [
        {"start": s.start, "end": s.end, "text": s.text, "no_speech_prob": s.no_speech_prob, "avg_logprob": s.avg_logprob}
        for s in segments]}


def listen(audio) -> str:
    """Ce que Whisper entend dans un son du worker (float32 24 kHz)."""
    if not _one_at_a_time.acquire(timeout=LONG_WAIT):
        raise TimeoutError("Whisper occupé")
    try:
        return " ".join(s["text"] for s in transcribe(tts.to_wav_bytes(audio))["segments"])
    finally:
        _one_at_a_time.release()


class Handler(BaseHTTPRequestHandler):
    timeout = 60  # un client muet ne bloque pas un fil d'exécution

    def _send(self, status: int, body: dict, headers: dict | None = None) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        for key, value in {"Content-Type": "application/json", "Content-Length": str(len(data)), **(headers or {})}.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        ok = self.path == "/health" and time.monotonic() - alive_at < DEAD_AFTER
        self._send(200 if ok else 503, {"ok": ok})

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            size = -1
        expected = f"Bearer {whisper_token(settings.JOB_SECRET)}"
        refused = None
        if self.path != "/transcribe" or not hmac.compare_digest(self.headers.get("Authorization", "").encode(), expected.encode()):
            refused = 401
        elif not 0 < size <= MAX_BYTES:
            refused = 413
        if refused:
            self.rfile.read(max(0, min(size, 65536)))  # sinon Windows et Linux coupent avant que la réponse soit lue
            return self._send(refused, {"error": "refusé"})
        audio = self.rfile.read(size)  # toujours lu : répondre avant la fin de l'envoi couperait la connexion
        if not _one_at_a_time.acquire(timeout=SHORT_WAIT):
            return self._send(503, {"error": "occupé"}, {"Retry-After": str(BUSY_RETRY)})
        started = time.monotonic()
        try:
            _model()
        except Exception as exc:  # noqa: BLE001 - modèle introuvable : ce n'est pas la faute de l'audio
            _one_at_a_time.release()
            log.error("Whisper local : modèle indisponible (%s)", type(exc).__name__)
            return self._send(503, {"error": "modèle"}, {"Retry-After": str(BUSY_RETRY)})
        try:
            result = transcribe(audio)
        except Exception as exc:  # noqa: BLE001 - audio illisible : jamais d'arrêt du serveur
            log.warning("Whisper local : échec (%s)", type(exc).__name__)
            return self._send(422, {"error": "audio illisible"})
        finally:
            del audio
            _one_at_a_time.release()
        log.info("Whisper local : %.0f s de son en %.0f s", result["duration"], time.monotonic() - started)
        self._send(200, result)

    def log_message(self, *args):  # pas de journal d'accès
        pass


def serve(port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
