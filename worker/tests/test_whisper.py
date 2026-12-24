"""Service Whisper local : mot de passe, taille, une seule demande à la fois, son illisible."""
import threading

import httpx
import pytest

from studoo.services.speech import whisper_token
from studoo_worker import settings, whisper


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(whisper, "_model", lambda: None)  # jamais le vrai modèle dans les tests rapides
    monkeypatch.setattr(whisper, "SHORT_WAIT", 0.2)
    s = whisper.serve(0)
    yield f"http://127.0.0.1:{s.server_address[1]}"
    s.shutdown()
    s.server_close()


AUTH = {"Authorization": f"Bearer {whisper_token(settings.JOB_SECRET)}"}


def test_password_and_size_are_checked(server, monkeypatch):
    monkeypatch.setattr(whisper, "transcribe", lambda audio: {"duration": len(audio), "segments": []})
    assert httpx.post(f"{server}/transcribe", content=b"son").status_code == 401
    assert httpx.post(f"{server}/transcribe", content=b"son", headers={"Authorization": "Bearer faux"}).status_code == 401
    assert httpx.post(f"{server}/transcribe", content=b"son", headers=AUTH).json() == {"duration": 3, "segments": []}
    monkeypatch.setattr(whisper, "MAX_BYTES", 2)
    assert httpx.post(f"{server}/transcribe", content=b"son", headers=AUTH).status_code == 413


def test_one_at_a_time_and_unreadable_audio(server, monkeypatch):
    started, go = threading.Event(), threading.Event()

    def slow(audio):
        started.set()
        go.wait(5)
        raise ValueError("illisible")

    monkeypatch.setattr(whisper, "transcribe", slow)
    codes = []
    t = threading.Thread(target=lambda: codes.append(httpx.post(f"{server}/transcribe", content=b"a", headers=AUTH).status_code))
    t.start()
    started.wait(5)
    busy = httpx.post(f"{server}/transcribe", content=b"b", headers=AUTH)
    go.set()
    t.join()
    assert busy.status_code == 503 and busy.headers["retry-after"] == "60" and codes == [422]


def test_health_follows_the_main_loop(server, monkeypatch):
    whisper.beat()
    assert httpx.get(f"{server}/health").status_code == 200
    monkeypatch.setattr(whisper, "alive_at", whisper.time.monotonic() - 1000)
    assert httpx.get(f"{server}/health").status_code == 503


def test_missing_model_is_not_blamed_on_the_audio(server, monkeypatch):
    def missing():
        raise OSError("pas de réseau")

    monkeypatch.setattr(whisper, "_model", missing)
    for _ in range(2):  # le verrou est rendu : pas de « occupé » définitif
        res = httpx.post(f"{server}/transcribe", content=b"a", headers=AUTH)
        assert res.status_code == 503 and res.json() == {"error": "modèle"}
