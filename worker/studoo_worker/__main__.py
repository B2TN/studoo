"""Lancement du worker.

    python -m studoo_worker loop   # tourne en continu (service toujours allumé)
    python -m studoo_worker once   # traite les tâches en attente puis s'arrête
"""
import logging
import socket
import sys
import threading
import time
import traceback

from studoo.services.litellm import AIError

from . import notify, pipelines, queue, voicecache, whisper

log = logging.getLogger("studoo.worker")
KEEP_ALIVE_SECONDS = 300
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
# httpx écrit chaque adresse appelée, clés d'accès comprises (Google, notifications) : jamais dans les journaux.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


def _keep_alive(job_id: str, stop: threading.Event) -> None:
    """Toutes les 5 min, tant que la tâche tourne (un seul appel au modèle peut durer plus que le verrou)."""
    while not stop.wait(KEEP_ALIVE_SECONDS):
        whisper.beat()
        try:
            queue.keep_alive(job_id)
        except Exception:  # noqa: BLE001 - coupure réseau passagère : on réessaiera au tour suivant
            log.warning("Verrou de la tâche %s non prolongé", job_id)


def _failed(job: dict, payload: dict, message: str, final: bool = False) -> None:
    final = final or job["attempts"] >= queue.settings.MAX_ATTEMPTS
    queue.fail(job["id"], message, final=final, attempts=job["attempts"])
    if final:
        notify.job_finished(job, payload.get("email", ""), ok=False)


def process_one() -> bool:
    claimed = queue.claim()
    if not claimed:
        return False
    job, payload = claimed
    log.info("Tâche %s (%s), essai %s", job["id"], job["kind"], job["attempts"])  # jamais le contenu ni le jeton

    def report(percent, step):
        if queue.is_cancelled(job["id"]):
            raise pipelines.Cancelled()
        queue.progress(job["id"], percent, step)

    stop = threading.Event()
    threading.Thread(target=_keep_alive, args=(job["id"], stop), daemon=True).start()
    try:
        file_id, name, note = pipelines.run(job, payload, report)
    except pipelines.Cancelled:
        voicecache.forget(job["id"])
        log.info("Tâche %s annulée par l'élève", job["id"])
        return True
    except AIError as exc:
        if exc.retry_in and queue.postpone(job, payload, exc.retry_in):
            log.info("Tâche %s remise en file (%s)", job["id"], exc.code)
            return True
        _failed(job, payload, exc.message if not exc.retry_in else
                "Les IA gratuites sont restées saturées trop longtemps. Relance la génération plus tard : le travail déjà fait est gardé 24 h.",
                final=bool(exc.retry_in))
        return True
    except Exception as exc:  # noqa: BLE001 - une tâche ratée ne doit jamais arrêter le worker
        log.error("Tâche %s en échec : %s", job["id"], type(exc).__name__)
        log.debug(traceback.format_exc())
        _failed(job, payload, str(exc) or type(exc).__name__)
        return True
    finally:
        stop.set()
    queue.finish(job["id"], file_id, name, note)
    notify.job_finished(job, payload.get("email", ""), ok=True, file_id=file_id)
    log.info("Tâche %s terminée", job["id"])
    return True


def main() -> None:
    from studoo import monitoring  # suivi des erreurs facultatif (SENTRY_DSN), sans aucune donnée personnelle
    from . import settings
    monitoring.setup(settings.SENTRY_DSN, component="worker")
    socket.setdefaulttimeout(60)  # un téléchargement de modèle qui se fige échoue (puis nouvel essai) au lieu de tout bloquer
    mode = sys.argv[1] if len(sys.argv) > 1 else "loop"
    if mode == "once":
        queue.purge()
        while process_one():
            pass
        return
    if settings.WHISPER_PORT:
        whisper.serve(settings.WHISPER_PORT)
    idle = 0
    while True:
        whisper.beat()
        try:
            if idle % 60 == 0:  # au démarrage, puis toutes les 5 min de calme
                queue.purge()
            if process_one():
                idle = 1
                continue
        except Exception as exc:  # noqa: BLE001 - base injoignable… : on attend au lieu de redémarrer en boucle
            log.error("Serveur de tâches en pause (%s) : nouvel essai dans 15 s", type(exc).__name__)
            time.sleep(10)
        idle += 1
        time.sleep(5)


if __name__ == "__main__":
    main()
