"""Vraies voix et vrai Whisper sur un texte court. Lancé seulement si les modèles sont déjà là (≈ 0,9 Go) :
MODELS_DIR=/chemin/des/modeles STUDOO_TEST_MODELS=1 python -m pytest tests/test_local_models.py
"""
import os

import pytest

from studoo_worker import tts, voices, whisper

pytestmark = pytest.mark.skipif(not os.environ.get("STUDOO_TEST_MODELS"), reason="modèles de voix non demandés")


def test_short_dialogue_is_spoken_then_understood():
    mp3, notice = voices.synthesize([("A", "La photosynthèse a lieu dans les chloroplastes."), ("B", "Et la plante respire aussi la nuit.")])
    assert notice in ("", voices.NOTICE_BACKUP) and 4 < len(mp3) * 8 / 96000 < 15
    text = " ".join(s["text"] for s in whisper.transcribe(mp3)["segments"]).lower()
    assert "photosynth" in text and "respire" in text


def test_punctuation_alone_is_silent():
    assert len(tts.say("…", "A")) == len(tts.say("!", "B")) == 0
