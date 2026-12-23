"""Contrôle des voix : Whisper (local) réécoute les phrases, et on compare ce qu'il entend au texte demandé.

La comparaison se fait sur la prononciation (espeak, déjà installé pour Kokoro), pas sur l'orthographe : « mille sept cent
quatre-vingt-neuf » et « 1789 », ou « ses » et « ces », sont identiques.
"""
import logging
from difflib import SequenceMatcher
from functools import lru_cache

import numpy as np

from . import tts, whisper

GAP = 0.4        # secondes de silence entre deux phrases réécoutées
MIN_SCORE = 0.75


@lru_cache(maxsize=1)
def _espeak():
    from kokoro_onnx.tokenizer import Tokenizer
    logging.getLogger("phonemizer").setLevel(logging.ERROR)  # ses avertissements n'aident pas et citent des lignes de texte
    return Tokenizer()


def _sounds(text: str) -> str:
    return "".join(c for c in _espeak().phonemize(text, "fr-fr") if c.isalpha() and c not in "ˈˌː")


def scores(texts: list[str], audios: list[np.ndarray]) -> list[float]:
    """Note de chaque phrase, de 0 (avalée) à 1 (tout est entendu, rien n'est ajouté). Une seule écoute pour toutes."""
    gap = tts.silence(GAP)
    heard = _sounds(whisper.listen(np.concatenate([part for audio in audios for part in (audio, gap)])))
    wanted = [_sounds(text) for text in texts]
    owner = [i for i, sounds in enumerate(wanted) for _ in sounds]
    found, added = [0] * len(texts), [0] * len(texts)
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, "".join(wanted), heard, autojunk=False).get_opcodes():
        if tag == "equal":
            for i in range(i1, i2):
                found[owner[i]] += 1
        elif owner and j2 - j1 > i2 - i1:
            added[owner[min(i1, len(owner) - 1)]] += (j2 - j1) - (i2 - i1)
    return [f / (len(w) + a) if w else 1.0 for f, a, w in zip(found, added, wanted)]
