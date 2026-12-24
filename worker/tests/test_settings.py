"""Réglages du serveur de tâches."""
import os


def test_settings_load_online_without_session_secret(monkeypatch):
    # En ligne : APP_URL en https, pas de SESSION_SECRET → la config du site ne doit pas bloquer le worker.
    from studoo.config import get_settings

    assert os.environ["SESSION_SECRET"]  # posé par studoo_worker/__init__.py
    monkeypatch.setenv("APP_URL", "https://studoo.bastos.work")
    get_settings.cache_clear()
    try:
        assert not get_settings().is_local
    finally:
        get_settings.cache_clear()
