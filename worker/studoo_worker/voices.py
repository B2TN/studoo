"""Voix des podcasts et des vidéos, fabriquées sur le processeur du serveur (rien ne sort).

Podcasts = dialogue à deux voix (A et B) ; vidéos = une seule (settings.VIDEO_VOICE).
1. Pocket TTS (narrator.py) : phrase par phrase, réécoutée ; volume réglé par un gain constant.
2. Secours : Kokoro et Piper (tts.py), pour TOUT le fichier : jamais deux moteurs mélangés dans un même podcast.
Gemini TTS : seulement avec la clé PERSONNELLE d'un élève qui a choisi Gemini pour les podcasts/vidéos.
Tout sort en MP3 24 kHz mono 96 kbit/s (media.MP3_ARGS).
"""
import base64
import logging
import re

import httpx

from . import media, narrator, pocket, settings, tts

log = logging.getLogger(__name__)

GEMINI_VOICES = {"A": "Kore", "B": "Puck"}
CHUNK_CHARS = 2500      # un MP3 par morceau : la progression avance et la mémoire reste petite
SENTENCE_PAUSE = 0.25   # secondes
TURN_PAUSE = 0.3        # entre deux répliques

NOTICE_GEMINI = "Gemini n'a pas répondu : ce fichier est lu par les voix de Studoo."
NOTICE_BACKUP = "Voix habituelles indisponibles : ce fichier est lu par des voix de secours, moins naturelles."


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


# ---------- Voix du serveur ----------
def _sentences(text: str) -> list[str]:
    """Coupe après « . ! ? … » quand une majuscule, un chiffre ou un guillemet suit, sauf après « M. » ou « Dr. »."""
    return [s for s in re.split(r"(?:(?<=[.!?…])|(?<=[.!?…]\s»))(?<!\bM\.)(?<!\bMM\.)(?<!\b[DP]r\.)\s+(?=[«\"“(—–-]?\s*[A-ZÀ-ÖØ-ÞŒ0-9])",
                                text.strip()) if s]


def _assemble(groups: list[list[tuple[str, str]]], sound) -> list:
    """Un son par groupe : phrases séparées par de courts silences ; `sound(orateur, phrase)` donne chaque phrase."""
    import numpy as np
    for group in groups:
        parts = [tts.silence(0)]
        for who, text in group:
            for sentence in _sentences(text):
                parts += [sound(who, sentence), tts.silence(SENTENCE_PAUSE)]
            parts.append(tts.silence(TURN_PAUSE))
        yield np.concatenate(parts)


def _pocket(groups: list[list[tuple[str, str]]], job_id: str, progress) -> list[bytes]:
    sentences = [(who, s) for group in groups for who, text in group for s in _sentences(text)]
    spoken = [i for i, (_, s) in enumerate(sentences) if any(c.isalnum() for c in s)]
    speakers = {sentences[i][0] for i in spoken}
    pocket.check_ready(speakers)
    audios = dict(zip(spoken, map(tts.trim, narrator.read([sentences[i] for i in spoken], job_id, progress))))
    for who in speakers:
        mine = [i for i in spoken if sentences[i][0] == who]
        audios.update(zip(mine, tts.level([audios[i] for i in mine])))
    order = iter(range(len(sentences)))
    return [media.mp3(audio / 2, media.LIMITER) for audio in _assemble(
        groups, lambda who, sentence: tts.fade(audios.get(next(order), tts.silence(0))))]


def _backup(groups: list[list[tuple[str, str]]], progress) -> list[bytes]:
    out = []
    for audio in _assemble(groups, lambda who, sentence: tts.say(sentence, who)):
        out.append(media.normalize_mp3(media.mp3(audio)))
        progress(len(out) / len(groups))
    return out


def synthesize_groups(groups: list[list[tuple[str, str]]], *, gemini_key: str = "", job_id: str = "",
                      progress=lambda done: None) -> Voiced:
    """Une liste de groupes de répliques (orateur « A »/« B », texte) → un MP3 par groupe, dans le même ordre."""
    out, notice = None, ""
    if gemini_key:
        try:
            out = [media.normalize_mp3(clip) for clip in _gemini(groups, gemini_key)]
        except Exception as exc:  # noqa: BLE001 - quota de l'élève épuisé, panne… : voix de Studoo
            log.warning("Gemini TTS (clé de l'élève) indisponible (%s) : voix locales",
                        getattr(getattr(exc, "response", None), "status_code", None) or type(exc).__name__)
            notice = NOTICE_GEMINI
    if out is None:
        try:
            out = _pocket(groups, job_id, progress)
        except pocket.PocketError as exc:
            log.warning("Pocket TTS indisponible (%s) : voix de secours", exc)
            out, notice = _backup(groups, progress), NOTICE_BACKUP
    result = Voiced(out)
    result.notice = notice
    return result


def synthesize(lines: list[tuple[str, str]], *, gemini_key: str = "", job_id: str = "",
               progress=lambda done: None) -> tuple[bytes, str]:
    """Un dialogue entier → (un seul MP3, message pour l'élève ou "")."""
    lines = [(who, " ".join(text.split())) for who, text in lines if text.strip()]
    if not lines:
        return media.silence_mp3(1), ""
    clips = synthesize_groups(_chunks(lines), gemini_key=gemini_key, job_id=job_id, progress=progress)
    return media.join_mp3(clips), clips.notice
