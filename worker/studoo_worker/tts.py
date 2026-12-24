"""Voix de SECOURS (Pocket TTS est la voix principale : pocket.py) et outils de son. Mesures : docs/CONTABO.md, « Voix ».

- A (animatrice, et voix des vidéos) : Kokoro 82M, voix « siwis » : la mieux comprise, mais la plus lente.
- B (animateur) : Piper « upmc-medium », locuteur « pierre » (CC BY-SA 4.0) : Kokoro n'a pas de voix d'homme française.
Allure « radio » : 5 % plus lent, réglé dans le moteur (pas d'étirement du son).
"""
import urllib.request
import wave
from functools import lru_cache
from io import BytesIO

import numpy as np

from . import settings

RATE = 24000
PACE = 0.95
LEVEL = 0.23  # volume moyen de la parole ≈ −16 LUFS (vérifié avec ebur128)
PIPER_VOICE, PIPER_SPEAKER = "upmc-medium", "pierre"
PIPER_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/fr/fr_FR"
KOKORO_BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"


def _fetch(url: str, name: str):
    path = settings.MODELS_DIR / name
    if not path.exists():
        settings.MODELS_DIR.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        urllib.request.urlretrieve(url, tmp)
        tmp.rename(path)
    return path


@lru_cache(maxsize=1)
def _piper(voice: str):
    from piper import PiperVoice
    speaker, quality = voice.split("-")
    model = _fetch(f"{PIPER_BASE}/{speaker}/{quality}/fr_FR-{voice}.onnx", f"fr_FR-{voice}.onnx")
    _fetch(f"{PIPER_BASE}/{speaker}/{quality}/fr_FR-{voice}.onnx.json", f"fr_FR-{voice}.onnx.json")
    return PiperVoice.load(str(model))


@lru_cache(maxsize=1)
def _kokoro():
    from kokoro_onnx import Kokoro
    return Kokoro(str(_fetch(f"{KOKORO_BASE}/kokoro-v1.0.onnx", "kokoro-v1.0.onnx")),
                  str(_fetch(f"{KOKORO_BASE}/voices-v1.0.bin", "voices-v1.0.bin")))


def _resample(audio: np.ndarray, src: int) -> np.ndarray:
    if src == RATE:
        return audio
    x = np.linspace(0, len(audio), int(len(audio) * RATE / src), endpoint=False)
    return np.interp(x, np.arange(len(audio)), audio).astype(np.float32)


def _piper_say(text: str) -> np.ndarray:
    from piper.config import SynthesisConfig
    voice, buf = _piper(PIPER_VOICE), BytesIO()
    config = SynthesisConfig(speaker_id=voice.config.speaker_id_map[PIPER_SPEAKER], length_scale=1 / PACE)
    with wave.open(buf, "wb") as w:
        voice.synthesize_wav(text, w, syn_config=config)
    buf.seek(0)
    with wave.open(buf, "rb") as w:
        src = w.getframerate()
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
    return _resample(pcm, src)


def say(text: str, speaker: str = "A") -> np.ndarray:
    """Une phrase → son (float32, 24 kHz)."""
    text = " ".join(text.split())
    if not any(c.isalnum() for c in text):
        return np.zeros(0, dtype=np.float32)
    if speaker == "B":
        return _piper_say(text)
    samples, rate = _kokoro().create(text, voice="ff_siwis", speed=PACE, lang="fr-fr")
    return _resample(np.asarray(samples, dtype=np.float32), rate)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(int(RATE * seconds), dtype=np.float32)


def _loud_parts(audio: np.ndarray) -> np.ndarray:
    """Volume (efficace) de chaque tranche de 20 ms."""
    size = RATE // 50
    blocks = audio[:len(audio) // size * size].reshape(-1, size)
    return np.sqrt(np.mean(blocks ** 2, axis=1))


def trim(audio: np.ndarray) -> np.ndarray:
    """Retire le silence autour d'une phrase (≈ 0,3 s avant et 0,45 s après avec Pocket) : les pauses sont ajoutées ensuite."""
    size, loud = RATE // 50, _loud_parts(audio)
    voiced = np.nonzero(loud > 0.03 * loud.max(initial=0))[0]
    return audio[max(0, voiced[0] - 4) * size:(voiced[-1] + 7) * size] if len(voiced) else audio


def fade(audio: np.ndarray, seconds: float = 0.008) -> np.ndarray:
    """Début et fin en fondu : pas de clic entre une phrase et un silence."""
    ramp = np.linspace(0, 1, min(int(RATE * seconds), len(audio) // 2), dtype=np.float32)
    out = audio.copy()
    out[:len(ramp)] *= ramp
    out[len(out) - len(ramp):] *= ramp[::-1]
    return out


def level(audios: list[np.ndarray], target: float = LEVEL, most: float = 12.0) -> list[np.ndarray]:
    """Même volume pour chaque voix (≈ −16 LUFS), par un gain CONSTANT sur toute la piste.

    Pas de loudnorm ici : il remonte les passages faibles, donc le souffle et le grain de la voix. Les rares pointes qui
    dépassent sont retenues à l'encodage (media.LIMITER).
    """
    loud = _loud_parts(np.concatenate(audios))
    speech = loud[loud > 0.1 * loud.max(initial=0)]
    if not len(speech):
        return audios
    gain = min(target / float(np.sqrt(np.mean(speech ** 2))), most)
    return [audio * gain for audio in audios]


def to_wav_bytes(audio: np.ndarray) -> bytes:
    buf = BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue()
