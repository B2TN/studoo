"""Lecture phrase par phrase par les voix principales, avec contrôle.

En réplique entière, Pocket avale parfois une phrase : chaque phrase est donc générée seule, puis réécoutée (check.py).
L'écoute se fait par paquets, car Whisper calcule toujours sur 30 s, même pour une phrase de 3 s.
"""
import logging

import numpy as np

from . import check, pocket, tts, voicecache

log = logging.getLogger(__name__)
TRIES = 3            # lectures d'une même phrase, au plus ; la mieux notée est gardée
CHECK_SECONDS = 25   # un paquet tient dans une fenêtre de Whisper


def _say(who: str, text: str) -> np.ndarray:
    try:
        return pocket.say(text, who)
    except pocket.PocketError as exc:
        log.warning("Pocket : %s, second essai", exc)
        return pocket.say(text, who)


def _best(batch: list[tuple[str, str]], audios: list[np.ndarray]) -> list[np.ndarray]:
    """Refait seulement les phrases mal lues, TRIES lectures au plus, et garde la meilleure version de chacune."""
    try:
        notes = check.scores([text for _, text in batch], audios)
        redone = 0
        for _ in range(TRIES - 1):
            bad = [i for i, note in enumerate(notes) if note < check.MIN_SCORE]
            if not bad:
                break
            redone += len(bad)
            again = [_say(*batch[i]) for i in bad]
            for i, audio, note in zip(bad, again, check.scores([batch[i][1] for i in bad], again)):
                if note > notes[i]:
                    audios[i], notes[i] = audio, note
    except pocket.PocketError:
        raise
    except Exception as exc:  # noqa: BLE001 - Whisper absent ou occupé : une voix non contrôlée vaut mieux que rien
        log.warning("Contrôle des voix impossible (%s) : phrases gardées sans contrôle", type(exc).__name__)
        return audios
    kept = [round(note, 2) for note in notes if note < check.MIN_SCORE]
    if redone:
        log.info("Contrôle des voix : %d relecture(s), %d phrase(s) encore imparfaite(s) %s", redone, len(kept), kept or "")
    return audios


def read(sentences: list[tuple[str, str]], job_id: str = "", progress=lambda done: None) -> list[np.ndarray]:
    """(orateur, phrase) → son de chaque phrase, dans l'ordre. Lève PocketError si Pocket ne peut pas tout lire."""
    done = {i: audio for i, (who, text) in enumerate(sentences) if (audio := voicecache.get(job_id, text, who)) is not None}
    batch, audios, seconds = [], [], 0.0
    todo = [i for i in range(len(sentences)) if i not in done]
    for i in todo:
        audio = _say(*sentences[i])
        batch.append(i)
        audios.append(audio)
        seconds += len(audio) / tts.RATE + check.GAP
        if seconds >= CHECK_SECONDS or i == todo[-1]:
            for j, best in zip(batch, _best([sentences[j] for j in batch], audios)):
                voicecache.put(job_id, sentences[j][1], sentences[j][0], best)
                done[j] = best
            batch, audios, seconds = [], [], 0.0
        progress((len(done) + 0.7 * len(batch)) / len(sentences))  # lue mais pas encore contrôlée : comptée en partie
    return [done[i] for i in range(len(sentences))]
