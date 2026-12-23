"""Itération 6 (C2) : par défaut, rien ne part chez Google ; Gemini seulement avec la clé de l'élève et là où il l'a choisi."""
import json

import httpx
import pytest
from sqlalchemy import select

KEY = "AIzaSyD-exemple_de_cle_gemini_1234567890"
SOURCES = {"sources": [{"title": "Cours 1", "text": "Une suite géométrique de raison q vérifie u(n+1) = q u(n)."}],
           "course": "Maths", "chapter": "Suites"}
FICHE = {"title": "Suites", "subtitle": "", "sections": [], "key_points": [], "mnemonic": "", "quiz": []}
OCR = {"text": "Chapitre 3", "language": "fr"}
AUDIO = b"\x1a\x45\xdf\xa3" + b"\x00" * 2000


@pytest.fixture
def real_ai(monkeypatch):
    """Comme en ligne : pas d'IA factice, LiteLLM configuré ; on enregistre chaque hôte appelé."""
    monkeypatch.setenv("AI_FAKE", "0")
    monkeypatch.setenv("LITELLM_API_KEY", "cle-litellm")
    from studoo.config import get_settings
    get_settings.cache_clear()
    calls = []

    async def fake_post(self, url, json=None, headers=None, **kw):
        host = httpx.URL(url).host
        calls.append({"host": host, "url": str(url), "headers": headers or {}, "json": json})
        if host == "generativelanguage.googleapis.com":
            body = {"candidates": [{"content": {"parts": [{"text": _json(FICHE if "sections" in str(json) else {})}]}}]}
        else:
            body = {"choices": [{"message": {"content": _json(FICHE if "key_points" in str(json) else OCR)}}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    async def fake_get(self, url, params=None, headers=None):  # vérification de la clé par Google
        return httpx.Response(200, json={}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    return calls


def _json(obj):
    return json.dumps(obj)


def test_by_default_the_fiche_is_written_through_litellm_never_google(logged, real_ai):
    res = logged.post("/api/ai/fiche", json=SOURCES)
    assert res.status_code == 200, res.text
    assert [c["host"] for c in real_ai] == ["litellm"]
    assert real_ai[0]["headers"]["Authorization"] == "Bearer cle-litellm"


def test_a_saved_key_alone_changes_nothing(logged, real_ai):
    assert logged.put("/api/me/gemini-key", json={"key": KEY}).json()["prefs"] == {
        "transcription": False, "classement": False, "fiche": False, "exercices": False,
        "photos": False, "podcast": False, "video": False}
    logged.post("/api/ai/fiche", json=SOURCES)
    assert all(c["host"] != "generativelanguage.googleapis.com" for c in real_ai)


def test_chosen_feature_uses_the_student_key_only_for_it(logged, real_ai):
    logged.put("/api/me/gemini-key", json={"key": KEY})
    logged.put("/api/me/gemini-key/prefs", json={"prefs": {"fiche": True}})
    assert logged.post("/api/ai/fiche", json=SOURCES).status_code == 200
    google = [c for c in real_ai if c["host"] == "generativelanguage.googleapis.com"]
    assert len(google) == 1 and google[0]["headers"]["x-goog-api-key"] == KEY and KEY not in google[0]["url"]
    real_ai.clear()
    logged.post("/api/ai/ocr", json={"images": [{"data": "aW1n"}]})  # « photos » non coché : LiteLLM
    assert [c["host"] for c in real_ai] == ["litellm"]


def test_back_to_default_at_any_time(logged, real_ai):
    logged.put("/api/me/gemini-key", json={"key": KEY})
    logged.put("/api/me/gemini-key/prefs", json={"prefs": {"fiche": True}})
    logged.put("/api/me/gemini-key/prefs", json={"prefs": {"fiche": False}})
    logged.post("/api/ai/fiche", json=SOURCES)
    assert [c["host"] for c in real_ai] == ["litellm"]
    logged.put("/api/me/gemini-key/prefs", json={"prefs": {"fiche": True}})
    assert logged.delete("/api/me/gemini-key").json()["set"] is False  # suppression en un clic
    real_ai.clear()
    logged.post("/api/ai/fiche", json=SOURCES)
    assert [c["host"] for c in real_ai] == ["litellm"]


def test_prefs_need_a_key_and_unknown_features_are_ignored(logged, real_ai):
    assert logged.put("/api/me/gemini-key/prefs", json={"prefs": {"fiche": True}}).status_code == 409
    logged.put("/api/me/gemini-key", json={"key": KEY})
    prefs = logged.put("/api/me/gemini-key/prefs", json={"prefs": {"fiche": True, "pirate": True}}).json()["prefs"]
    assert "pirate" not in prefs and prefs["fiche"] is True


def test_transcription_with_gemini_only_when_chosen(logged, real_ai, monkeypatch):
    from studoo.services import speech
    used = []

    async def fake_transcribe(audio, mime):
        used.append("studoo")
        return {"language": "fr", "segments": [], "duration": 1.0}

    monkeypatch.setattr(speech, "transcribe", fake_transcribe)
    logged.put("/api/me/gemini-key", json={"key": KEY})
    logged.post("/api/ai/transcribe", content=AUDIO, headers={"Content-Type": "audio/webm"})
    assert used == ["studoo"] and not real_ai
    logged.put("/api/me/gemini-key/prefs", json={"prefs": {"transcription": True}})
    logged.post("/api/ai/transcribe", content=AUDIO, headers={"Content-Type": "audio/webm"})
    assert used == ["studoo"] and real_ai[0]["host"] == "generativelanguage.googleapis.com"


def test_no_site_ai_configured_is_said_clearly(logged, monkeypatch):
    monkeypatch.setenv("AI_FAKE", "0")
    monkeypatch.setenv("LITELLM_API_KEY", "")
    monkeypatch.setenv("APP_URL", "https://studoo-app.vercel.app")
    from studoo.config import get_settings
    get_settings.cache_clear()
    from studoo.services import ai
    import asyncio
    from studoo.services.schemas import Fiche
    with pytest.raises(Exception) as exc:
        asyncio.run(ai.generate_json(feature="fiche", tier="flash", sub="dev-user", schema=Fiche, prompt="x"))
    assert exc.value.status_code == 503


def test_key_never_logged(logged, real_ai, caplog):
    logged.put("/api/me/gemini-key", json={"key": KEY})
    logged.put("/api/me/gemini-key/prefs", json={"prefs": {"fiche": True}})
    logged.post("/api/ai/fiche", json=SOURCES)
    assert KEY not in caplog.text
    from studoo import db
    with db.get_engine().connect() as conn:
        assert KEY not in str(conn.execute(select(db.user_keys)).first())


def test_long_course_is_written_in_sections_and_counts_once(logged, real_ai):
    text = "Une suite géométrique de raison q. " * 700  # ≈ 24 500 caractères : 4 sections
    res = logged.post("/api/ai/fiche", json={**SOURCES, "sources": [{"title": "Long", "text": text}]})
    assert res.status_code == 200 and res.json()["notice"] == "" and len(real_ai) == 4
    assert all(len(c["json"]["messages"][-1]["content"]) < 10_000 for c in real_ai)
    assert logged.get("/api/ai/quota").json()["user"]["used"] == 1


def test_too_long_course_is_said_to_the_student(logged, real_ai):
    res = logged.post("/api/ai/fiche", json={**SOURCES, "sources": [{"title": "Énorme", "text": "mot " * 45_000}]})
    assert "seul le début" in res.json()["notice"] and len(real_ai) == 6


def test_scanned_pdf_is_read_in_small_batches(logged, real_ai):
    res = logged.post("/api/ai/ocr", json={"images": [{"data": "aW1n"}] * 8})
    assert res.json()["text"].count("Chapitre 3") == 3 and [c["json"]["model"] for c in real_ai] == ["studoo-vision"] * 3


def test_saturated_ai_gives_a_french_message_and_retry_after(logged, real_ai, monkeypatch):
    async def busy(self, url, **kw):
        return httpx.Response(429, headers={"retry-after": "600"}, json={}, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx.AsyncClient, "post", busy)
    res = logged.post("/api/ai/classify", json={"excerpt": "La photosynthèse"})
    assert res.status_code == 429 and res.headers["retry-after"] == "600"
    assert res.json()["detail"]["message"] == "Les IA gratuites sont saturées : réessaie dans environ 10 min."


def test_saturation_in_the_middle_keeps_the_sections_already_written(logged, real_ai, monkeypatch):
    first, calls = httpx.AsyncClient.post, []

    async def busy_after_two(self, url, **kw):
        calls.append(url)
        if len(calls) > 2:
            return httpx.Response(429, headers={"retry-after": "600"}, json={}, request=httpx.Request("POST", url))
        return await first(self, url, **kw)
    monkeypatch.setattr(httpx.AsyncClient, "post", busy_after_two)
    res = logged.post("/api/ai/fiche", json={**SOURCES, "sources": [{"title": "Long", "text": "Une suite. " * 2200}]})
    assert res.status_code == 200 and "ne couvre que le début" in res.json()["notice"] and len(calls) == 3
