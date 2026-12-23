"""Temps d'attente estimé des générations : une fourchette honnête, pas une fausse précision.

Une tâche = attente (file, une tâche à la fois ; pause si les IA gratuites sont saturées) + travail.
- Le travail dépend de la « taille » de la demande (minutes de podcast/vidéo, pages lues, longueur des cours) :
  on l'exprime en secondes fixes + secondes par unité.
- Les fourchettes viennent des VRAIES durées des dernières générations du même type (tous élèves confondus,
  sans aucun contenu : seulement des dates et une taille). Tant qu'il y en a trop peu, on part des ordres
  de grandeur ci-dessous.
- Pendant le travail, l'estimation est corrigée avec la progression réelle ; si c'est plus long que prévu,
  on le dit (« late ») et on recalcule à partir de la vitesse observée.
"""
from datetime import datetime

# (secondes fixes, secondes par unité) pour le bas et le haut de la fourchette.
# Voix mesurées sur le serveur Contabo (Muse, 23/12/2026) : 1 min de son en ≈ 45 s. S'y ajoutent le contrôle de chaque phrase
# (≈ 20 s par minute, mesuré sur un PC) et l'écriture par les IA gratuites, estimée large. L'historique réel prend vite le relais.
PRIORS = {
    "podcast": ((45, 50), (180, 85)),    # unité : minute de podcast demandée
    "video": ((30, 50), (120, 85)),      # unité : minute de vidéo
    "fiche": ((10, 1), (60, 10)),       # unité : 1 000 caractères de cours
    "exercices": ((15, 1), (90, 12)),   # unité : 1 000 caractères de cours
    "correction": ((15, 8), (90, 40)),   # unité : photo de copie
    "ocr": ((5, 5), (60, 90)),           # unité : page (IA de vision, ou lecteur local si elle est saturée)
    "timetable": ((15, 0), (90, 0)),     # robot de connexion à l'emploi du temps
}
WAKE = (3, 15)        # le serveur regarde la file toutes les 5 s
MIN_HISTORY = 3


def _seconds(a: datetime | None, b: datetime | None) -> float | None:
    if not a or not b:
        return None
    if a.tzinfo is None and b.tzinfo is not None:
        a = a.replace(tzinfo=b.tzinfo)
    if b.tzinfo is None and a.tzinfo is not None:
        b = b.replace(tzinfo=a.tzinfo)
    return (b - a).total_seconds()


def _quantile(values: list[float], q: float) -> float:
    values = sorted(values)
    i = min(len(values) - 1, max(0, round(q * (len(values) - 1))))
    return values[i]


def model(kind: str, history: list[dict]) -> dict:
    """Fourchettes (réveil, travail par unité) d'un type de tâche, à partir des dernières tâches terminées."""
    (fix_lo, per_lo), (fix_hi, per_hi) = PRIORS.get(kind, ((30, 0), (120, 0)))
    wake_lo, wake_hi = WAKE
    waits = [w for h in history if (w := _seconds(h["created_at"], h["started_at"])) is not None and 0 <= w < 1800]
    works = []
    for h in history:
        w = _seconds(h["started_at"], h["finished_at"])
        if w is not None and 0 < w < 4 * 3600:
            works.append(w / max(1, h.get("size") or 1))
    if len(waits) >= MIN_HISTORY:
        wake_lo, wake_hi = _quantile(waits, 0.2), max(_quantile(waits, 0.85), _quantile(waits, 0.2) + 20)
    measured = None
    if len(works) >= MIN_HISTORY:
        measured = (_quantile(works, 0.2), max(_quantile(works, 0.85), _quantile(works, 0.2) * 1.3))
    return {"wake": (wake_lo, wake_hi), "fixed": (fix_lo, fix_hi), "per": (per_lo, per_hi), "measured": measured}


def work_range(m: dict, size: int) -> tuple[float, float]:
    size = max(1, size or 1)
    if m["measured"]:  # durée réelle par unité, mesurée sur les dernières tâches
        return m["measured"][0] * size, m["measured"][1] * size
    return m["fixed"][0] + m["per"][0] * size, m["fixed"][1] + m["per"][1] * size


def estimate(job: dict, m: dict, now: datetime, ahead: int = 0, parallel: int = 1) -> dict | None:
    """Temps restant estimé {low, high} en secondes, `ahead` tâches devant, `late` si plus long que prévu."""
    status = job["status"]
    if status not in {"queued", "running"}:
        return None
    lo, hi = work_range(m, job.get("size") or 1)
    if status == "queued":
        waited = max(0.0, _seconds(job["created_at"], now) or 0)
        wake_lo, wake_hi = m["wake"]
        queue_extra = (ahead // max(1, parallel)) * (lo + hi) / 2  # les tâches devant passent par groupes
        pause = max(0.0, _seconds(now, job.get("locked_until")) or 0)  # reportée : quota des IA gratuites épuisé
        low = max(5.0, wake_lo - waited, pause) + lo + queue_extra
        high = max(20.0, wake_hi - waited, pause) + hi + queue_extra
        return {"low": round(low), "high": round(max(high, low + 30)), "ahead": ahead,
                "late": not ahead and not pause and waited > wake_hi + 120}
    elapsed = max(0.0, _seconds(job.get("started_at") or job["created_at"], now) or 0)
    progress = max(0, min(99, job.get("progress") or 0))
    low, high = lo - elapsed, hi - elapsed
    late = elapsed > hi
    if progress >= 10:  # vitesse observée : le reste prend environ autant que ce qui est fait, au prorata
        by_speed = elapsed * (100 - progress) / progress
        low = min(max(low, by_speed * 0.7), by_speed) if not late else by_speed * 0.8
        high = max(high, by_speed * 1.3)
    low, high = max(5.0, low), max(20.0, high)
    return {"low": round(low), "high": round(max(high, low + 20)), "ahead": 0, "late": late}
