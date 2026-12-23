"""Écriture (Gemini de l'élève s'il l'a choisi, sinon LiteLLM) et voix (Gemini de l'élève s'il l'a choisi, sinon locales)."""
import base64
import json

import httpx
import numpy as np
import pytest

from studoo.config import get_settings
from studoo.services import litellm
from studoo_worker import media, pipelines, tts, voices, writer

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}


@pytest.fixture
def http(monkeypatch):
    """Tous les appels HTTP (synchrones et asynchrones) passent par `http.handler` ; `http.seen` = hôtes appelés."""
    monkeypatch.setenv("LITELLM_API_KEY", "cle-litellm")
    get_settings.cache_clear()

    class Fake:
        seen, handler = [], None
    fake = Fake()
    fake.seen = []

    def route(request):
        fake.seen.append(request.url.host)
        return fake.handler(request)

    sync, asyn = httpx.Client, httpx.AsyncClient
    monkeypatch.setattr(httpx, "Client", lambda **kw: sync(transport=httpx.MockTransport(route), **kw))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: asyn(transport=httpx.MockTransport(route), **kw))
    return fake


def chat(content):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def test_without_student_choice_only_litellm_is_called(http):
    def handler(req):
        assert req.headers["authorization"] == "Bearer cle-litellm"
        assert "Marie Durand" not in req.content.decode()
        return chat('{"ok": true}')
    http.handler = handler
    assert writer.write("cours de Marie Durand", SCHEMA, name="Marie Durand") == {"ok": True}
    assert http.seen == ["litellm"]


def test_student_choice_of_gemini_goes_first_then_studoo(http):
    def handler(req):
        if req.url.host == "generativelanguage.googleapis.com":
            assert req.headers["x-goog-api-key"] == "cle-eleve" and "cle-eleve" not in str(req.url)
            return httpx.Response(429)  # quota de l'élève épuisé : on repasse sur les IA de Studoo
        return chat('{"ok": false}')
    http.handler = handler
    assert writer.write("cours", SCHEMA, gemini_key="cle-eleve") == {"ok": False}
    assert http.seen == ["generativelanguage.googleapis.com", "litellm"]


def test_saturation_reaches_the_queue(http):
    http.handler = lambda req: httpx.Response(429, headers={"retry-after": "1200"}, json={})
    with pytest.raises(litellm.AIError) as exc:
        writer.write("cours", SCHEMA)
    assert exc.value.retry_in == 1200


@pytest.fixture
def fake_voice(monkeypatch):
    """Voix de secours moquées (Pocket coupé : ses tests sont dans test_pocket.py)."""
    said = []
    monkeypatch.setattr(voices.settings, "POCKET_ENABLED", False)
    monkeypatch.setattr(tts, "say", lambda text, who: said.append((who, text)) or np.zeros(tts.RATE // 2, dtype=np.float32))
    return said


def test_local_voices_read_sentence_by_sentence_with_pauses(http, fake_voice):
    done = []
    audio, notice = voices.synthesize([("A", "Bonjour. Ça va ?"), ("B", "Salut !")], progress=done.append)
    assert fake_voice == [("A", "Bonjour."), ("A", "Ça va ?"), ("B", "Salut !")] and done == [1.0]
    assert notice == voices.NOTICE_BACKUP and http.seen == []  # rien ne sort du serveur
    assert media.seconds(audio) == pytest.approx(3 * 0.75 + 2 * 0.3, abs=0.15)


def test_gemini_voice_only_with_the_student_key_then_local_with_notice(http, fake_voice):
    pcm = base64.b64encode(b"\0\0" * 12000).decode()  # 0,5 s de silence brut
    http.handler = lambda req: httpx.Response(200, json={"candidates": [{"content": {"parts": [{"inlineData": {"data": pcm}}]}}]})
    audio, notice = voices.synthesize([("A", "Bonjour")], gemini_key="cle-eleve")
    assert notice == "" and not fake_voice and 0.4 < media.seconds(audio) < 0.7
    http.handler = lambda req: httpx.Response(403)
    audio, notice = voices.synthesize([("A", "Bonjour")], gemini_key="cle-eleve")
    assert notice == voices.NOTICE_BACKUP and fake_voice == [("A", "Bonjour")]
    assert len(f"voiceNote{notice}".encode()) <= 124  # limite de Google Drive par propriété


def script(words):
    return {"title": "Les suites", "host_a": "Léa", "host_b": "Hugo",
            "lines": [{"speaker": "AB"[i % 2], "text": "mot " * (words // 10)} for i in range(10)]}


@pytest.fixture
def voiced(monkeypatch):
    monkeypatch.setattr(pipelines.voices, "synthesize", lambda lines, **k: (media.silence_mp3(1), ""))


def test_podcast_is_written_in_short_sections(monkeypatch, voiced):
    prompts = []
    monkeypatch.setattr(writer, "write", lambda prompt, schema, **k: prompts.append((prompt, k)) or script(500))
    text = "\n\n".join(f"Paragraphe {i} " + "x" * 700 for i in range(30))
    payload = {"sources": [{"title": "C", "text": text}], "options": {"minutes": 10}}
    pipelines.podcast(payload, lambda p, s: None)
    assert len(prompts) == 3 and all(len(p) < 11_000 and k["max_tokens"] <= 3000 for p, k in prompts)
    assert "Paragraphe 0 " in prompts[0][0] and "Paragraphe 29 " in prompts[2][0]
    assert "SUITE du podcast" in prompts[1][0] and "récapitulatif" in prompts[2][0]


def test_too_short_podcast_gets_a_bounded_bonus(monkeypatch, voiced):
    prompts = []
    monkeypatch.setattr(writer, "write", lambda prompt, schema, **k: prompts.append(prompt) or script(100))
    pipelines.podcast({"sources": [{"title": "C", "text": "Cours"}], "options": {"minutes": 10}}, lambda p, s: None)
    assert len(prompts) == 6 and "BONUS" in prompts[3]  # 3 sections + 3 bonus au plus, jamais sans fin


def test_photo_reading_falls_back_to_the_local_reader_once(monkeypatch):
    from studoo_worker import ocr
    calls = []

    def write(*a, **k):
        calls.append(1)
        raise litellm.saturated(3600)
    monkeypatch.setattr(writer, "write", write)
    monkeypatch.setattr(ocr, "read_page", lambda img: f"texte {img}")
    payload = {"images": ["1", "2", "3"], "options": {}}
    data, *_ = pipelines.ocr(payload, lambda p, s: None)
    assert calls == [1] and "texte 1" in data.decode() and "texte 3" in data.decode()
    assert payload["notice"] == ocr.NOTICE_LOCAL


def test_long_dialogue_is_split_in_order():
    lines = [("A" if i % 2 else "B", "mot " * 200) for i in range(30)]
    groups = voices._chunks(lines)
    assert len(groups) > 1 and [line for g in groups for line in g] == lines
    assert all(sum(len(t) for _, t in g) <= voices.CHUNK_CHARS + 1000 for g in groups)


def test_video_slides_are_timed_on_the_voice(monkeypatch):
    slides = [{"title": f"D{i}", "bullets": ["a"], "doodle": "idea", "narration": f"Texte {i}"} for i in range(6)]
    monkeypatch.setattr(pipelines.writer, "write", lambda *a, **k: {"title": "Photosynthèse", "slides": slides})
    clips = [media.silence_mp3(1 + i) for i in range(6)]
    monkeypatch.setattr(pipelines.voices, "synthesize_groups", lambda groups, **k: voices.Voiced(clips[:len(groups)]))
    data, name, mime, kind, props, audio = pipelines.video(
        {"sources": [{"title": "C", "text": "Cours"}], "options": {"format": "short"}}, lambda p, s: None)
    doc = json.loads(data)
    assert kind == "video-anim" and name == "Vidéo — Photosynthèse.json" and len(doc["slides"]) == 6
    gap = media.seconds(media.silence_mp3(0.7))
    assert doc["slides"][1]["start"] == pytest.approx(media.seconds(clips[0]) + gap, abs=0.02)
    assert doc["slides"][5]["end"] == pytest.approx(sum(media.seconds(c) for c in clips) + 5 * gap, abs=0.05)
    # Le fichier final dure bien ce que prévoit le calage (pas de décalage qui s'accumule).
    assert doc["duration"] == pytest.approx(media.seconds(audio), abs=0.15)
