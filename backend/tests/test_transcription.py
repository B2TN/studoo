"""Transcription gratuite : Groq Whisper par LiteLLM, puis Whisper local du serveur de tâches ; erreurs distinctes."""
import httpx
import pytest

from studoo.config import get_settings
from studoo.services import litellm, speech

AUDIO = b"\x1a\x45\xdf\xa3" + b"\x00" * 2000
WHISPER = {"text": "…", "duration": 15.0, "language": "french", "segments": [
    {"start": 0, "end": 4, "text": " Aujourd'hui, la photosynthèse.", "no_speech_prob": 0.01, "avg_logprob": -0.2},
    {"start": 4.2, "end": 7, "text": " C'est la nourriture des plantes.", "no_speech_prob": 0.01, "avg_logprob": -0.2},
    {"start": 12, "end": 15, "text": " Elles ne mangent pas ?", "no_speech_prob": 0.02, "avg_logprob": -0.3}]}


@pytest.fixture
def services(monkeypatch):
    """Faux LiteLLM et faux Whisper local : `replies[hôte]` = réponses à donner dans l'ordre, `seen` = demandes reçues."""
    monkeypatch.setenv("AI_FAKE", "0")
    monkeypatch.setenv("LITELLM_API_KEY", "cle-test")
    monkeypatch.setenv("STUDOO_WHISPER_URL", "http://worker:8010")
    get_settings.cache_clear()
    replies, seen = {"litellm": [], "worker": []}, []

    def handler(request):
        request.read()
        seen.append(request)
        reply = replies[request.url.host].pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    real = httpx.AsyncClient

    async def no_sleep(_seconds):
        pass

    monkeypatch.setattr(litellm.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return replies, seen


def send(client, mime="audio/webm;codecs=opus", audio=AUDIO):
    return client.post("/api/ai/transcribe?index=0", content=audio, headers={"Content-Type": mime})


def test_empty_recording_has_its_own_message(logged):
    res = send(logged, audio=b"\x1a\x45\xdf\xa3")
    assert res.status_code == 422 and res.json()["detail"]["code"] == "empty_audio"


def test_too_big_chunk_is_refused_before_any_call(logged, services):
    res = send(logged, audio=b"x" * (4 * 1024 * 1024 + 1))
    assert res.status_code == 413 and res.json()["detail"]["code"] == "too_big" and not services[1]


@pytest.mark.parametrize("mime,name", [("audio/webm;codecs=opus", "cours.webm"), ("audio/mp4", "cours.mp4"),
                                       ("audio/ogg;codecs=opus", "cours.ogg")])
def test_groq_whisper_through_litellm_with_the_right_file_name(logged, services, mime, name):
    replies, seen = services
    replies["litellm"] = [httpx.Response(200, json=WHISPER)]
    data = send(logged, mime).json()
    assert str(seen[0].url) == "http://litellm:4000/v1/audio/transcriptions" and len(seen) == 1
    sent = seen[0].content
    assert f'filename="{name}"'.encode() in sent and b"studoo-transcription" in sent and AUDIO in sent
    # Whisper ne sait pas qui parle : aucun faux « Professeur » ; une longue pause = nouveau paragraphe.
    assert data["segments"] == [
        {"speaker": "", "text": "Aujourd'hui, la photosynthèse. C'est la nourriture des plantes."},
        {"speaker": "", "text": "Elles ne mangent pas ?"}]
    assert data["duration"] == 15


def test_exhausted_quota_uses_the_local_whisper(logged, services):
    replies, seen = services
    replies["litellm"] = [httpx.Response(429, headers={"retry-after": "1800"}, json={})]
    replies["worker"] = [httpx.Response(200, json=WHISPER)]
    assert len(send(logged).json()["segments"]) == 2
    local = seen[1]
    assert str(local.url) == "http://worker:8010/transcribe" and local.content == AUDIO
    assert local.headers["authorization"] == f"Bearer {speech.whisper_token(get_settings().job_secret)}"
    assert get_settings().job_secret not in str(local.headers)


def test_raw_aac_goes_straight_to_the_local_whisper(logged, services):
    replies, seen = services
    replies["worker"] = [httpx.Response(200, json=WHISPER)]
    assert send(logged, "audio/aac").status_code == 200 and [r.url.host for r in seen] == ["worker"]


def test_everything_busy_says_when_to_try_again(logged, services):
    replies, _ = services
    replies["litellm"] = [httpx.Response(429, headers={"retry-after": "1800"}, json={})]
    replies["worker"] = [httpx.Response(503, headers={"retry-after": "120"})]
    res = send(logged)
    assert res.status_code == 429 and res.headers["retry-after"] == "120"
    assert res.json()["detail"]["message"] == "La transcription gratuite est saturée : réessaie dans environ 2 min."


def test_without_local_whisper_errors_stay_distinct(logged, services, monkeypatch):
    replies, _ = services
    monkeypatch.setattr(get_settings(), "studoo_whisper_url", "")
    replies["litellm"] = [httpx.Response(401), httpx.Response(400), httpx.ConnectError("x"), httpx.ConnectError("x"),
                          httpx.Response(200, text="pas du json")]
    codes = [send(logged).json()["detail"]["code"] for _ in range(4)]
    assert codes == ["stt_unconfigured", "bad_audio", "stt_unreachable", "stt_error"]


def test_silence_is_not_filled_with_invented_sentences(logged, services):
    replies, _ = services
    replies["litellm"] = [httpx.Response(200, json={"duration": 20, "segments": [
        {"start": 0, "end": 5, "text": "Sous-titres réalisés par la communauté d'Amara.org"},
        {"start": 5, "end": 9, "text": "Bonjour", "no_speech_prob": 0.9, "avg_logprob": -1.2}]})]
    data = send(logged).json()
    assert data["segments"] == [] and data["duration"] == 20  # son bien reçu, vraiment aucune parole


def test_a_failed_try_does_not_use_the_student_quota(logged, services):
    replies, _ = services
    used = lambda: logged.get("/api/ai/quota").json()["user"]["used"]  # noqa: E731
    before = used()
    replies["litellm"] = [httpx.Response(429, headers={"Retry-After": "900"})]
    replies["worker"] = [httpx.Response(503, headers={"Retry-After": "60"})]
    assert send(logged).status_code == 429 and used() == before
    replies["litellm"] = [httpx.Response(200, json=WHISPER)]
    assert send(logged).status_code == 200 and used() == before + 1


def test_silent_litellm_is_tried_once_then_the_local_whisper(logged, services):
    replies, seen = services
    replies["litellm"] = [httpx.ReadTimeout("silence")] * 3
    replies["worker"] = [httpx.Response(200, json=WHISPER)]
    assert send(logged).status_code == 200 and [r.url.host for r in seen] == ["litellm", "worker"]
