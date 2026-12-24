"""IA gratuites saturées : la tâche attend sans rien perdre, reprend où elle en était, et n'insiste jamais sans fin."""
from datetime import timedelta

from studoo import db
from studoo.jobcrypto import open_payload
from studoo.services import litellm
from studoo_worker import __main__ as main
from studoo_worker import notify, pipelines, queue, settings
from test_worker import add_job, get


def stop_waiting(jid):
    with db.get_engine().begin() as conn:
        conn.execute(db.jobs.update().where(db.jobs.c.id == jid).values(locked_until=db.now() - timedelta(seconds=1)))


def utc(value):
    return value if value.tzinfo else value.replace(tzinfo=db.now().tzinfo)


def test_saturated_job_waits_then_resumes_only_the_missing_sections(monkeypatch):
    jid = add_job()
    done, saturated = [], [True]

    def work(payload, report):
        for i in range(3):
            def write(i=i):
                if i == 1 and saturated[0]:
                    raise litellm.saturated(900)
                done.append(i)
                return {"n": i}
            queue.step(payload, f"p{i}", write)
        return b"x", "Podcast — T.mp3", "audio/mpeg", "podcast", {}

    monkeypatch.setattr(pipelines, "PIPELINES", {"podcast": work})
    monkeypatch.setattr(pipelines.drive, "access_token", lambda rt: "tok")
    monkeypatch.setattr(pipelines.drive, "find_job_file", lambda *a: None)
    monkeypatch.setattr(pipelines.drive, "upload", lambda token, **kw: {"id": "f1", "name": kw["name"]})
    monkeypatch.setattr(notify, "_push", lambda *a: 1)
    assert main.process_one() is True
    row = get(jid)
    assert row["status"] == "queued" and row["attempts"] == 0 and "reprise automatique vers" in row["step"]
    assert timedelta(minutes=14) < utc(row["locked_until"]) - db.now() < timedelta(minutes=16)
    assert '"n"' not in row["payload"]  # avancement chiffré
    assert open_payload(settings.JOB_SECRET, row["payload"])["parts"] == {"p0": {"n": 0}}
    assert main.process_one() is False  # pas avant l'heure prévue
    saturated[0] = False
    stop_waiting(jid)
    assert main.process_one() is True
    assert get(jid)["status"] == "done" and done == [0, 1, 2] and get(jid)["payload"] is None


def test_waiting_job_does_not_block_the_others():
    first, second = add_job(), add_job()
    job, payload = queue.claim()
    assert job["id"] == first and queue.postpone(job, payload, 600)
    assert queue.claim()[0]["id"] == second


def test_waits_are_bounded_then_fail_with_a_clear_message(monkeypatch):
    jid = add_job()
    monkeypatch.setattr(notify, "_push", lambda *a: 1)

    def busy(payload, report):
        raise litellm.saturated(60)

    monkeypatch.setattr(pipelines, "PIPELINES", {"podcast": busy})
    for _ in range(queue.MAX_WAITS):
        main.process_one()
        assert get(jid)["status"] == "queued"
        assert utc(get(jid)["locked_until"]) - db.now() <= timedelta(hours=1)
        stop_waiting(jid)
    main.process_one()
    row = get(jid)
    assert row["status"] == "failed" and "saturées trop longtemps" in row["error"]
    assert open_payload(settings.JOB_SECRET, row["payload"])["waits"] == 0  # « Relancer » repart à neuf


def test_cancelled_job_is_never_written_back():
    jid = add_job()
    _, payload = queue.claim()
    with db.get_engine().begin() as conn:
        conn.execute(db.jobs.update().where(db.jobs.c.id == jid).values(status="cancelled", payload=None))
    queue.step(payload, "p0", lambda: {"n": 0})
    assert get(jid)["payload"] is None


def test_database_outage_pauses_the_loop_instead_of_crashing(monkeypatch):
    class Stop(BaseException):
        pass
    calls = []

    def broken():
        calls.append(1)
        if len(calls) == 3:
            raise Stop
        raise ConnectionError("base injoignable")

    monkeypatch.setattr(main.sys, "argv", ["studoo_worker", "loop"])
    monkeypatch.setattr(settings, "WHISPER_PORT", 0)
    monkeypatch.setattr(main, "process_one", broken)
    monkeypatch.setattr(main.time, "sleep", lambda s: None)
    try:
        main.main()
    except Stop:
        pass
    assert len(calls) == 3


def test_failure_message_only_after_all_tries_and_written_parts_are_kept(monkeypatch):
    jid = add_job()
    written, sent = [], []

    def work(payload, report):
        queue.step(payload, "p0", lambda: written.append(1) or {"n": 0})
        raise litellm.AIError("ai_bad_output", "Réponse de l'IA illisible. Réessaie.")

    monkeypatch.setattr(pipelines, "PIPELINES", {"podcast": work})
    monkeypatch.setattr(notify, "_push", lambda *a: sent.append(1) or 1)
    for _ in range(settings.MAX_ATTEMPTS - 1):
        main.process_one()
        assert get(jid)["status"] == "queued" and not sent
    main.process_one()
    row = get(jid)
    assert row["status"] == "failed" and "illisible" in row["error"] and written == [1] and sent == [1]
    assert open_payload(settings.JOB_SECRET, row["payload"])["parts"] == {"p0": {"n": 0}}  # « Relancer » repart de là
