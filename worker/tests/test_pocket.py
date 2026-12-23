"""Voix principales (Pocket TTS, moqué) : processus, phrases, contrôle, cache, repli, secrets."""
import io
import json
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
import pytest

from studoo_worker import check, media, narrator, pocket, pocket_server, settings, tts, voicecache, voices

ROOT = Path(__file__).resolve().parents[2]
FAKE = Path(__file__).with_name("fake_pocket.py")


@pytest.fixture
def engine(monkeypatch, tmp_path):
    """Pocket « installé » : faux processus et deux fichiers de voix vides."""
    monkeypatch.setattr(settings, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(settings, "POCKET_ENABLED", True)
    monkeypatch.setattr(settings, "POCKET_PYTHON", sys.executable)
    monkeypatch.setattr(settings, "POCKET_TIMEOUT", 5)
    monkeypatch.setattr(pocket, "SERVER", FAKE)
    paths = {}
    for who in "AB":
        paths[who] = tmp_path / f"voix-{who}.safetensors"
        paths[who].write_bytes(b"etat")
    monkeypatch.setattr(settings, "POCKET_VOICES", paths)
    monkeypatch.setattr(check, "scores", lambda texts, audios: [1.0] * len(texts))
    yield paths
    pocket.stop()


@pytest.fixture
def said(monkeypatch):
    """Phrases demandées à Pocket ; `said.cut` = phrases avalées à la première tentative."""
    class Said(list):
        cut = set()
    log = Said()

    def say(text, who):
        swallowed = text in log.cut and (who, text) not in log
        log.append((who, text))
        return np.full(10 if swallowed else 2400, 0.1, dtype=np.float32)
    monkeypatch.setattr(pocket, "say", say)
    return log


@pytest.fixture
def backup(monkeypatch):
    spoken = []
    monkeypatch.setattr(tts, "say", lambda text, who: spoken.append((who, text)) or np.zeros(2400, dtype=np.float32))
    return spoken


# ---------- processus ----------
def test_model_is_loaded_once_and_kept(engine):
    assert len(pocket.say("Bonjour.", "A")) == 24 * 8
    pid = pocket._proc.pid
    pocket.say("Salut.", "B")
    assert pocket._proc.pid == pid


def test_process_gets_no_secret_and_stays_offline(engine, monkeypatch):
    for name in ("HF_TOKEN", "JOB_SECRET", "DATABASE_URL", "LITELLM_API_KEY"):
        monkeypatch.setenv(name, "valeur-secrete")
    pocket.stop()
    env = pocket._start()["env"]
    assert "HF_HUB_OFFLINE" in env
    assert not {"HF_TOKEN", "JOB_SECRET", "DATABASE_URL", "LITELLM_API_KEY"} & set(env)


def test_refused_sentence_keeps_the_process_alive(engine):
    pocket.say("Bonjour.", "A")
    pid = pocket._proc.pid
    with pytest.raises(pocket.PocketError):
        pocket.say("REFUSE", "A")
    assert pocket._proc.pid == pid and len(pocket.say("Bonjour.", "A"))


@pytest.mark.parametrize("text", ["FIGE", "MEURT"])
def test_stuck_or_dead_process_is_an_error_then_restarts(engine, monkeypatch, text):
    pocket.say("Bonjour.", "A")
    monkeypatch.setattr(settings, "POCKET_TIMEOUT", 0.5)
    with pytest.raises(pocket.PocketError):
        pocket.say(text, "A")
    monkeypatch.setattr(settings, "POCKET_TIMEOUT", 5)
    assert len(pocket.say("Bonjour.", "A"))


def test_real_server_speaks_the_protocol_and_hides_details(monkeypatch, tmp_path):
    """Le vrai pocket_server, avec un faux modèle : threads réglés, voix chargée une fois, erreur sans contenu."""
    loaded, threads = [], []

    class Model:
        sample_rate = 24000

        def get_state_for_audio_prompt(self, path):
            loaded.append(path)
            return "etat"

        def generate_audio(self, state, text):
            if "secret" in text:
                raise RuntimeError(text)
            return types.SimpleNamespace(numpy=lambda: np.ones(3, dtype=np.float32))
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(set_num_threads=threads.append))
    monkeypatch.setitem(sys.modules, "pocket_tts", types.SimpleNamespace(
        TTSModel=types.SimpleNamespace(load_model=lambda language: Model())))
    asks = [{"voice": "v.safetensors", "text": t} for t in ("un", "secret", "deux")]
    out = io.BytesIO()
    pocket_server.serve("french_24l", 3, [json.dumps(a).encode() for a in asks], out)
    ok = b'{"samples": 3}\n' + np.ones(3, dtype="<f4").tobytes()
    assert out.getvalue() == b'{"rate": 24000}\n' + ok + b'{"error": "RuntimeError"}\n' + ok
    assert threads == [3] and loaded == [Path("v.safetensors")]


# ---------- phrases ----------
@pytest.mark.parametrize("text, expected", [
    ("Bonjour. Ça va ? Oui !", ["Bonjour.", "Ça va ?", "Oui !"]),
    ("« Attends, tu veux dire que… ? » Exactement !", ["« Attends, tu veux dire que… ? »", "Exactement !"]),
    ("M. Dupont calcule 3,5 m. Puis il conclut… et s'arrête.", ["M. Dupont calcule 3,5 m.", "Puis il conclut… et s'arrête."]),
    ("Sans point final", ["Sans point final"]),
])
def test_lines_are_cut_into_sentences(text, expected):
    assert voices._sentences(text) == expected


def test_swallowed_sentence_alone_is_redone(engine, said, monkeypatch):
    said.cut = {"Deux."}
    monkeypatch.setattr(check, "scores", lambda texts, audios: [0.1 if len(a) < 100 else 1.0 for a in audios])
    audios = narrator.read([("A", "Un."), ("B", "Deux."), ("A", "Trois.")])
    assert said == [("A", "Un."), ("B", "Deux."), ("A", "Trois."), ("B", "Deux.")]
    assert [len(a) for a in audios] == [2400] * 3


def test_progress_moves_with_each_sentence_and_only_forward(engine, said, monkeypatch):
    monkeypatch.setattr(narrator, "CHECK_SECONDS", 1.5)
    seen = []
    narrator.read([("A", f"Phrase {i}.") for i in range(9)], progress=seen.append)
    assert len(seen) == 9 and seen == sorted(seen) and 0 < seen[0] < 0.2 and seen[-1] == 1


def test_retries_are_bounded_and_the_best_version_wins(engine, monkeypatch, caplog):
    caplog.set_level("INFO")
    sizes = iter([100, 300, 200])
    monkeypatch.setattr(pocket, "say", lambda text, who: np.full(next(sizes), 0.1, dtype=np.float32))
    monkeypatch.setattr(check, "scores", lambda texts, audios: [len(a) / 1000 for a in audios])
    assert len(narrator.read([("A", "Contenu privé.")])[0]) == 300
    assert "1 phrase" in caplog.text and "privé" not in caplog.text


def test_unavailable_check_does_not_block_the_voice(engine, said, monkeypatch):
    def broken(texts, audios):
        raise RuntimeError("Whisper absent")
    monkeypatch.setattr(check, "scores", broken)
    assert len(narrator.read([("A", "Un.")])) == 1 and said == [("A", "Un.")]


# ---------- contrôle ----------
def test_scores_tolerate_numbers_and_spelling_but_not_missing_words(monkeypatch):
    texts = ["La Révolution commence en mille sept cent quatre-vingt-neuf.", "Les ordres sont abolis.", "Le roi quitte Versailles."]
    audios = [np.zeros(10, dtype=np.float32)] * 3
    monkeypatch.setattr(check.whisper, "listen", lambda audio: "La révolution commence en 1789. Le roi quitte Versaille.")
    good, swallowed, homophone = check.scores(texts, audios)
    assert good > check.MIN_SCORE and homophone > check.MIN_SCORE and swallowed < 0.4


def test_scores_drop_when_the_voice_babbles(monkeypatch):
    monkeypatch.setattr(check.whisper, "listen", lambda audio: "Exactement, et la la la voilà encore des mots inventés.")
    assert check.scores(["Exactement."], [np.zeros(10, dtype=np.float32)])[0] < check.MIN_SCORE


# ---------- cache ----------
def test_same_sentence_is_read_from_the_encrypted_cache(engine, said):
    first = narrator.read([("A", "Un."), ("B", "Un.")], "tache1")
    again = narrator.read([("A", "Un."), ("B", "Un.")], "tache1")
    assert said == [("A", "Un."), ("B", "Un.")]  # la voix compte dans la clé, la seconde lecture ne refait rien
    assert all(np.allclose(a, b, atol=1e-3) for a, b in zip(first, again))
    files = [f for f in (settings.MODELS_DIR / "voice-cache").rglob("*") if f.is_file()]
    assert len(files) == 2 and all(first[0][:50].tobytes() not in f.read_bytes() for f in files)
    engine["A"].write_bytes(b"autre voix")
    narrator.read([("A", "Un.")], "tache1")
    assert len(said) == 3


def test_cache_is_erased_with_the_job_and_after_24_hours(engine, said):
    narrator.read([("A", "Un.")], "tache1")
    narrator.read([("A", "Un.")], "tache2")
    voicecache.forget("tache1")
    assert [d.name for d in (settings.MODELS_DIR / "voice-cache").iterdir()] == ["tache2"]
    voicecache.purge(max_age=3600)
    assert (settings.MODELS_DIR / "voice-cache" / "tache2").exists()
    voicecache.purge(max_age=-1)
    assert not (settings.MODELS_DIR / "voice-cache" / "tache2").exists()


def test_unreadable_cache_is_ignored(engine, said):
    narrator.read([("A", "Un.")], "tache1")
    for f in (settings.MODELS_DIR / "voice-cache").rglob("*.voix"):
        f.write_bytes(b"abime")
    assert len(narrator.read([("A", "Un.")], "tache1")[0]) == 2400


# ---------- assemblage et repli ----------
def test_dialogue_uses_both_pocket_voices_with_pauses(engine, said, backup):
    done = []
    audio, notice = voices.synthesize([("A", "Bonjour. Ça va ?"), ("B", "Salut !")], progress=done.append)
    assert said == [("A", "Bonjour."), ("A", "Ça va ?"), ("B", "Salut !")] and not backup and notice == ""
    assert media.seconds(audio) == pytest.approx(3 * 0.1 + 3 * 0.25 + 2 * 0.3, abs=0.12) and done[-1] == 1.0


def test_level_is_a_constant_gain():
    voice = np.concatenate([np.full(4800, 0.05), np.full(4800, 0.001)]).astype(np.float32)
    out = tts.level([voice, np.zeros(0, dtype=np.float32)])[0]
    assert out[0] == pytest.approx(tts.LEVEL, rel=0.01) and tts.LEVEL / 0.05 < 12
    assert out[0] / out[-1] == pytest.approx(50, rel=0.01)  # le bruit de fond n'est pas remonté plus que la voix


def test_silence_around_a_sentence_is_trimmed():
    voice = np.concatenate([np.zeros(7200), np.full(24000, 0.1), np.zeros(12000)]).astype(np.float32)
    assert 1.0 <= len(tts.trim(voice)) / tts.RATE <= 1.25
    assert len(tts.trim(np.zeros(4800, dtype=np.float32))) == 4800


def test_progress_tells_the_time_left_and_never_goes_back():
    from studoo_worker import pipelines
    seen = []
    progress = pipelines._voice_progress(lambda p, s: seen.append((p, s)), 1500, 94)
    progress(0.5)
    progress(1)
    assert [p for p, _ in seen] == [25, 59.5, 94] and "encore ≈ 11 min" in seen[0][1]


def test_fades_remove_clicks():
    out = tts.fade(np.ones(2400, dtype=np.float32))
    assert out[0] == 0 and out[-1] == 0 and out[1200] == 1


@pytest.mark.parametrize("breakage", ["disabled", "no_voice", "no_python", "dies"])
def test_backup_voices_read_everything_with_an_honest_notice(engine, backup, monkeypatch, breakage, caplog):
    line = "MEURT" if breakage == "dies" else "Deux."
    if breakage == "disabled":
        monkeypatch.setattr(settings, "POCKET_ENABLED", False)
    if breakage == "no_voice":
        engine["B"].unlink()
    if breakage == "no_python":
        monkeypatch.setattr(settings, "POCKET_PYTHON", "/absent/python")
    audio, notice = voices.synthesize([("A", "Un."), ("B", line)])
    assert backup == [("A", "Un."), ("B", line)] and notice == voices.NOTICE_BACKUP and media.seconds(audio) > 0.5
    assert len(f"voiceNote{notice}".encode()) <= 124  # limite de Google Drive par propriété
    assert breakage == "disabled" or "voix de secours" in caplog.text


def test_gemini_failure_is_told_when_pocket_reads_instead(engine, said, monkeypatch):
    def refused(groups, key):
        raise RuntimeError("quota")
    monkeypatch.setattr(voices, "_gemini", refused)
    _, notice = voices.synthesize([("A", "Un.")], gemini_key="cle-eleve")
    assert notice == voices.NOTICE_GEMINI and said == [("A", "Un.")]


def test_local_photo_reader_frees_pocket_memory(engine, monkeypatch):
    from studoo_worker import ocr
    pocket.say("Bonjour.", "A")
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace())
    monkeypatch.setitem(sys.modules, "transformers", types.SimpleNamespace())
    with pytest.raises(ImportError):  # pas de vrai modèle ici : seul compte l'arrêt de Pocket avant le chargement
        ocr._model()
    assert pocket._proc is None


# ---------- dépôt ----------
def test_repository_contains_no_voice_state_nor_token():
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n")
    assert not [f for f in files if f.endswith((".safetensors", ".wav", ".voix"))]
    token = "hf" + "_"
    import re
    for f in filter(None, files):
        path = ROOT / f
        if path.is_file() and path.stat().st_size < 1_000_000:
            assert not re.search(token + r"[A-Za-z0-9]{30,}", path.read_text(encoding="utf-8", errors="ignore")), f


def test_students_never_see_the_readers_names():
    import re
    names = re.compile(r"nadine|\br[ée]mi\b|ezwa|siwis", re.I)
    pages = [p for p in (ROOT / "frontend").rglob("*") if p.suffix in {".html", ".js", ".txt", ".mjs"}
             and not {"node_modules", "dist"} & set(p.parts)]
    assert len(pages) > 20 and not [p.name for p in pages if names.search(p.read_text(encoding="utf-8"))]


def test_process_killed_between_two_sentences_is_replaced(engine):
    pocket.say("Un.", "A")
    pocket._proc.kill()
    pocket._proc.wait()
    with pytest.raises(pocket.PocketError):
        pocket.say("Deux.", "A")
    assert pocket._proc is None
    assert len(pocket.say("Trois.", "A"))


def test_broken_pipe_while_closing_still_means_backup_voices(engine):
    """Linux : fermer un tuyau cassé relance l'erreur ; elle ne doit pas sortir de stop()."""
    pocket.say("Un.", "A")
    real = pocket._proc.stdin

    class Broken:
        def write(self, data):
            raise BrokenPipeError

        def close(self):
            real.close()
            raise BrokenPipeError
    pocket._proc.stdin = Broken()
    with pytest.raises(pocket.PocketError):
        pocket.say("Deux.", "A")
    assert pocket._proc is None


def test_photo_reader_is_unloaded_after_its_pages(monkeypatch):
    from studoo_worker import ocr
    freed = []
    monkeypatch.setattr(ocr, "_model", types.SimpleNamespace(cache_clear=lambda: freed.append(1)))
    monkeypatch.setattr(ocr, "read_page", lambda img: "texte")

    def saturated(*a, **k):
        raise ocr.AIError("quota", "saturé")
    monkeypatch.setattr(ocr.writer, "write", saturated)
    texts, local = ocr.read_pages({"images": ["x", "y"]}, lambda p, s: None, 0, 100)
    assert texts == ["texte", "texte"] and local and freed == [1]


def test_bar_never_goes_back_when_backup_voices_start_over():
    from studoo_worker import pipelines
    seen = []
    progress = pipelines._voice_progress(lambda p, s: seen.append(p), 1500, 94)
    for done in (0.6, 0.1, 0.7):
        progress(done)
    assert seen == sorted(seen)
