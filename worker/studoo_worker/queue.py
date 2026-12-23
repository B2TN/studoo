"""File d'attente dans la base Postgres partagée avec l'API.

Une tâche passe par : queued → running → done (ou failed / cancelled).
Le « verrou » (locked_until) permet de reprendre une tâche si le worker
s'arrête en plein milieu (redémarrage, panne). Sur une tâche « queued », il veut dire « pas avant »
(IA gratuites saturées : voir postpone).
"""
from datetime import timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select, update

from studoo import db
from studoo.jobcrypto import open_payload, seal_payload

from . import settings, voicecache

MAX_WAITS = 12  # attentes de 5, 10, 20, 40 puis 60 min : ≈ 9 h au plus, puis échec avec un message clair


def claim():
    """Prend la plus ancienne tâche disponible ; renvoie (ligne, contenu déchiffré) ou None."""
    now = db.now()
    with db.get_engine().begin() as conn:
        query = (select(db.jobs)
                 .where(or_((db.jobs.c.status == "queued") & or_(db.jobs.c.locked_until.is_(None), db.jobs.c.locked_until < now),
                            (db.jobs.c.status == "running") & (db.jobs.c.locked_until < now)))
                 .order_by(db.jobs.c.created_at).limit(1))
        if conn.dialect.name == "postgresql":
            query = query.with_for_update(skip_locked=True)  # deux workers ne prennent jamais la même tâche
        row = conn.execute(query).mappings().first()
        if not row:
            return None
        attempts = row["attempts"] + 1
        if attempts > settings.MAX_ATTEMPTS or not row["payload"]:
            conn.execute(update(db.jobs).where(db.jobs.c.id == row["id"]).values(
                status="failed", payload=None, error="Abandon après plusieurs essais.", finished_at=now))
            return None
        conn.execute(update(db.jobs).where(db.jobs.c.id == row["id"]).values(
            status="running", attempts=attempts, started_at=now, step="Démarrage",
            locked_until=now + timedelta(minutes=settings.LOCK_MINUTES)))
    payload = open_payload(settings.JOB_SECRET, row["payload"])
    if payload is None:
        fail(row["id"], "Contenu illisible (clé JOB_SECRET différente ?)", final=True)
        return None
    payload["job_id"] = row["id"]
    return dict(row, attempts=attempts), payload


def progress(job_id: str, percent: int, step: str) -> None:
    with db.get_engine().begin() as conn:
        conn.execute(update(db.jobs).where(db.jobs.c.id == job_id, db.jobs.c.status == "running").values(
            progress=max(0, min(99, int(percent))), step=step[:160],
            locked_until=db.now() + timedelta(minutes=settings.LOCK_MINUTES)))


def keep_alive(job_id: str) -> None:
    """Prolonge le verrou pendant une longue étape (sinon une autre machine reprendrait la tâche en double)."""
    with db.get_engine().begin() as conn:
        conn.execute(update(db.jobs).where(db.jobs.c.id == job_id, db.jobs.c.status == "running").values(
            locked_until=db.now() + timedelta(minutes=settings.LOCK_MINUTES)))


def save(payload: dict) -> None:
    """Garde l'avancement (textes déjà écrits), chiffré, effacé avec le reste à la fin de la tâche."""
    if payload.get("job_id"):
        with db.get_engine().begin() as conn:  # « running » : ne jamais réécrire le contenu d'une tâche annulée
            conn.execute(update(db.jobs).where(db.jobs.c.id == payload["job_id"], db.jobs.c.status == "running").values(
                payload=seal_payload(settings.JOB_SECRET, payload)))


def step(payload: dict, key: str, work):
    """Fait `work()` une seule fois par tâche : après une panne ou une attente, une partie déjà écrite n'est pas refaite."""
    parts = payload.setdefault("parts", {})
    if key not in parts:
        parts[key] = work()
        save(payload)
    return parts[key]


def postpone(job: dict, payload: dict, retry_in: float) -> bool:
    """IA gratuites saturées : la tâche attend dans la file, sans perdre un essai ni le travail déjà fait.

    Renvoie False quand elle a déjà trop attendu (l'appelant déclare alors l'échec).
    """
    waits = payload.get("waits", 0)
    payload["waits"] = 0 if waits >= MAX_WAITS else waits + 1  # « Relancer » repart avec une patience neuve
    save(payload)
    if waits >= MAX_WAITS:
        return False
    delay = min(3600, max(retry_in, 300 * 2 ** min(waits, 4)))
    until = db.now() + timedelta(seconds=delay)
    with db.get_engine().begin() as conn:
        conn.execute(update(db.jobs).where(db.jobs.c.id == job["id"], db.jobs.c.status == "running").values(
            status="queued", attempts=job["attempts"] - 1, locked_until=until,
            step=f"IA gratuites saturées : reprise automatique vers {until.astimezone(ZoneInfo('Europe/Paris')):%H h %M}"))
    return True


def is_cancelled(job_id: str) -> bool:
    with db.get_engine().connect() as conn:
        return conn.execute(select(db.jobs.c.status).where(db.jobs.c.id == job_id)).scalar() == "cancelled"


def finish(job_id: str, file_id: str, name: str, note: str = "") -> None:
    voicecache.forget(job_id)
    with db.get_engine().begin() as conn:
        conn.execute(update(db.jobs).where(db.jobs.c.id == job_id).values(
            status="done", progress=100, step="Terminé", payload=None,  # contenu et jeton effacés
            result_file_id=file_id, result_name=name[:200], note=note[:300], finished_at=db.now(), locked_until=None))


def fail(job_id: str, error: str, *, final: bool = False, attempts: int = 0) -> None:
    """Échec : nouvel essai automatique si possible, sinon « failed » (contenu gardé 24 h pour « Relancer »)."""
    retry = not final and attempts < settings.MAX_ATTEMPTS
    with db.get_engine().begin() as conn:
        conn.execute(update(db.jobs).where(db.jobs.c.id == job_id).values(
            status="queued" if retry else "failed", error=error[:300], locked_until=None,
            step="Nouvel essai bientôt" if retry else "Échec", finished_at=None if retry else db.now()))


def purge() -> None:
    """Efface le contenu des tâches échouées depuis plus de 24 h (minimum de données gardées)."""
    voicecache.purge(settings.KEEP_FAILED_HOURS * 3600)
    limit = db.now() - timedelta(hours=settings.KEEP_FAILED_HOURS)
    with db.get_engine().begin() as conn:
        conn.execute(update(db.jobs).where(db.jobs.c.status.in_(["failed", "cancelled"]),
                                           db.jobs.c.finished_at < limit,
                                           db.jobs.c.payload.is_not(None)).values(payload=None))
