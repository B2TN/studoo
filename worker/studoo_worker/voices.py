"""Voix des podcasts et des vidéos : voix françaises open source, sur le processeur du serveur (rien ne sort).

Podcasts = dialogue à deux voix (A et B) ; vidéos = voix A seule (voix choisies et mesurées : tts.py, docs/CONTABO.md).
Allure « radio » : un peu plus lent (réglé dans le moteur de voix : pas d'étirement du son), phrases découpées, pauses
entre les phrases et les répliques, volume égalisé (−16 LUFS). Tout sort en MP3 24 kHz mono 96 kbit/s (media.MP3_ARGS).
Gemini TTS : seulement avec la clé PERSONNELLE d'un élève qui a choisi Gemini pour les podcasts/vidéos.
"""
import base64
import logging
import re

import httpx

from . import media, settings, tts

log = logging.getLogger(__name__)

GEMINI_VOICES = {"A": "Kore", "B": "Puck"}
CHUNK_CHARS = 2500      # un MP3 par morceau : la progression avance et la mémoire reste petite
SENTENCE_PAUSE = 0.25   # secondes
TURN_PAUSE = 0.3        # entre deux répliques

NOTICE_GEMINI = "Gemini n'a pas répondu : ce fichier est lu par les voix de Studoo."


class Voiced(list):
    """Liste de MP3 (un par groupe), avec `notice` : message pour l'élève si le moteur choisi n'a pas répondu."""
    notice = ""


def _chunks(lines: list[tuple[str, str]]) -> list[list[tuple[str, str]]]:
    out, cur, size = [], [], 0
    for line in lines:
        if cur and size + len(line[1]) > CHUNK_CHARS:
            out.append(cur)
            cur, size = [], 0
        cur.append(line)
        size += len(line[1])
    return out + ([cur] if cur else [])


# ---------- Gemini TTS (clé de l'élève) ----------
def _gemini_one(lines: list[tuple[str, str]], key: str, client: httpx.Client) -> bytes:
    speakers = sorted({who for who, _ in lines})
    if len(speakers) > 1:
        text = "Lis ce dialogue en français, sur un ton vivant et chaleureux :\n" + "\n".join(f"{w}: {t}" for w, t in lines)
        speech = {"multiSpeakerVoiceConfig": {"speakerVoiceConfigs": [
            {"speaker": s, "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": GEMINI_VOICES[s]}}} for s in speakers]}}
    else:
        text = "Lis ce texte en français, sur un ton clair et chaleureux :\n" + " ".join(t for _, t in lines)
        speech = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": GEMINI_VOICES[speakers[0]]}}}
    res = client.post(f"{settings.GEMINI_URL}/{settings.GEMINI_TTS_MODEL}:generateContent", headers={"x-goog-api-key": key}, json={
        "contents": [{"parts": [{"text": text}]}],
        "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": speech}})
    res.raise_for_status()
    data = res.json()["candidates"][0]["content"]["parts"][0]["inlineData"]["data"]
    return media.pcm_to_mp3(base64.b64decode(data))


def _gemini(groups: list[list[tuple[str, str]]], key: str) -> list[bytes]:
    with httpx.Client(timeout=300) as client:
        return [_gemini_one(g, key, client) for g in groups]  # l'une après l'autre : petit quota gratuit


# ---------- Voix open source locales ----------
def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?…])\s+", text.strip()) if s]


def _local(groups: list[list[tuple[str, str]]], progress) -> list[bytes]:
    import numpy as np
    out = []
    for i, group in enumerate(groups):
        parts = [tts.silence(0)]
        for who, text in group:
            for sentence in _sentences(text):
                parts += [tts.say(sentence, who), tts.silence(SENTENCE_PAUSE)]
            parts.append(tts.silence(TURN_PAUSE))
        out.append(media.mp3(np.concatenate(parts)))
        progress((i + 1) / len(groups))
    return out


def synthesize_groups(groups: list[list[tuple[str, str]]], *, gemini_key: str = "", progress=lambda done: None) -> Voiced:
    """Une liste de groupes de répliques (orateur « A »/« B », texte) → un MP3 par groupe, dans le même ordre."""
    out, notice = None, ""
    if gemini_key:
        try:
            out = _gemini(groups, gemini_key)
        except Exception as exc:  # noqa: BLE001 - quota de l'élève épuisé, panne… : voix de Studoo
            log.warning("Gemini TTS (clé de l'élève) indisponible (%s) : voix locales",
                        getattr(getattr(exc, "response", None), "status_code", None) or type(exc).__name__)
            notice = NOTICE_GEMINI
    if out is None:
        out = _local(groups, progress)
    result = Voiced(media.normalize_mp3(clip) for clip in out)
    result.notice = notice
    return result


def synthesize(lines: list[tuple[str, str]], *, gemini_key: str = "", progress=lambda done: None) -> tuple[bytes, str]:
    """Un dialogue entier → (un seul MP3, message pour l'élève ou "")."""
    lines = [(who, " ".join(text.split())) for who, text in lines if text.strip()]
    if not lines:
        return media.silence_mp3(1), ""
    clips = synthesize_groups(_chunks(lines), gemini_key=gemini_key, progress=progress)
    return media.join_mp3(clips), clips.notice
