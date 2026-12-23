"""Client LiteLLM : succès, quota épuisé, panne, réponse malformée, photos, vie privée (aucun appel réseau réel)."""
import asyncio
import json
import logging

import httpx
import pytest

from studoo.config import Settings, get_settings
from studoo.services import litellm
from studoo.services.schemas import VideoScript

KEY = "cle-litellm-de-test"
SCHEMA = {"type": "object", "required": ["title", "lines"], "properties": {
    "title": {"type": "string"},
    "lines": {"type": "array", "items": {"$ref": "#/$defs/Line"}}},
    "$defs": {"Line": {"type": "object", "required": ["who"], "properties": {"who": {"type": "string", "enum": ["A", "B"]}}}}}
GOOD = {"title": "Suites", "lines": [{"who": "A"}]}


def answer(content, status=200, headers=None):
    if status != 200:
        return httpx.Response(status, json={"error": {"message": content}}, headers=headers)
    text = content if isinstance(content, str) else json.dumps(content)
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}], "usage": {}})


@pytest.fixture
def proxy(monkeypatch):
    """Faux serveur LiteLLM : `proxy.replies` = réponses à donner ; `proxy.seen` = demandes reçues."""
    monkeypatch.setenv("LITELLM_API_KEY", KEY)
    get_settings.cache_clear()

    class Proxy:
        replies, seen, waits = [], [], []
    p = Proxy()
    p.replies, p.seen, p.waits = [], [], []

    def handler(request):
        p.seen.append(request)
        reply = p.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    real = httpx.AsyncClient

    async def no_sleep(seconds):
        p.waits.append(seconds)

    monkeypatch.setattr(litellm.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(litellm.asyncio, "sleep", no_sleep)
    return p


def ask(**kw):
    return asyncio.run(litellm.chat_json("Écris un script.", SCHEMA, **kw))


def body(request):
    return json.loads(request.content)


def test_text_goes_only_to_litellm_with_the_logical_model(proxy):
    proxy.replies = [answer(GOOD)]
    assert ask() == GOOD
    req = proxy.seen[0]
    assert str(req.url) == "http://litellm:4000/v1/chat/completions"
    assert req.headers["authorization"] == f"Bearer {KEY}" and "api-key" not in req.headers
    assert body(req)["model"] == "studoo-texte" and body(req)["response_format"]["type"] == "json_schema"


def test_reasoning_margin_is_added_to_max_tokens(proxy):
    proxy.replies = [answer(GOOD)]
    ask(max_tokens=1000)
    assert body(proxy.seen[0])["max_tokens"] == 1000 + litellm.REASONING_MARGIN


def test_429_respects_retry_after_then_succeeds(proxy):
    proxy.replies = [answer("quota", 429, {"retry-after": "7"}), answer(GOOD)]
    assert ask(patience=20) == GOOD and proxy.waits == [7.0]


def test_429_reads_the_delay_litellm_writes_in_its_message(proxy):
    proxy.replies = [answer("No deployments available for selected model, Try again in 12 seconds.", 429), answer(GOOD)]
    ask(patience=20)
    assert proxy.waits == [12.0]


def test_long_retry_after_gives_up_at_once_with_a_french_message(proxy):
    proxy.replies = [answer("quota", 429, {"retry-after": "900"})]
    with pytest.raises(litellm.AIError) as exc:
        ask(patience=20)
    err = exc.value
    assert err.code == "ai_saturated" and err.status == 429 and err.retry_in == 900 and proxy.waits == []
    assert err.message == "Les IA gratuites sont saturées : réessaie dans environ 15 min."


def test_429_never_retries_forever(proxy):
    proxy.replies = [answer("quota", 429)] * 20
    with pytest.raises(litellm.AIError):
        ask(patience=60)
    assert len(proxy.seen) == litellm.MAX_TRIES and sum(proxy.waits) <= 60


@pytest.mark.parametrize("failure", [httpx.ConnectError("refusée"), httpx.ReadTimeout("trop long")])
def test_unreachable_or_slow_proxy_is_a_clear_retryable_error(proxy, failure):
    proxy.replies = [failure] * 20
    with pytest.raises(litellm.AIError) as exc:
        ask()
    assert exc.value.code == "ai_unreachable" and exc.value.retry_in > 0 and len(proxy.seen) <= 2


def test_malformed_answer_is_asked_again(proxy):
    proxy.replies = [answer("Voici ton script : {pas du json"), answer(GOOD)]
    assert ask() == GOOD
    proxy.replies = [answer({"title": "sans les répliques"}), answer({"title": "x", "lines": [{"who": "C"}]}), answer("non")]
    with pytest.raises(litellm.AIError) as exc:
        ask()
    assert exc.value.code == "ai_bad_output"


def test_json_wrapped_in_markdown_is_understood(proxy):
    proxy.replies = [answer("Bien sûr !\n```json\n" + json.dumps(GOOD) + "\n```")]
    assert ask() == GOOD


def test_schema_refused_by_the_provider_falls_back_to_the_prompt(proxy):
    proxy.replies = [answer("response_format is not supported", 400), answer(GOOD)]
    assert ask() == GOOD
    assert "response_format" not in body(proxy.seen[1])
    assert '"lines"' in body(proxy.seen[1])["messages"][0]["content"]  # le format attendu est toujours rappelé


@pytest.mark.parametrize("status", [401, 403, 404])
def test_wrong_key_or_unknown_model_is_not_retried(proxy, status):
    proxy.replies = [answer("refusé", status)]
    with pytest.raises(litellm.AIError) as exc:
        ask()
    assert exc.value.code == "ai_unconfigured" and len(proxy.seen) == 1


def test_photos_use_the_vision_model_with_their_real_type(proxy):
    proxy.replies = [answer(GOOD)]
    ask(images=["/9j/AAAA", "iVBORAAA"])
    sent = body(proxy.seen[0])
    urls = [p["image_url"]["url"] for p in sent["messages"][-1]["content"] if p["type"] == "image_url"]
    assert sent["model"] == "studoo-vision"
    assert urls == ["data:image/jpeg;base64,/9j/AAAA", "data:image/png;base64,iVBORAAA"]


def test_vision_quota_exhausted_says_photos(proxy):
    proxy.replies = [answer("quota", 429, {"retry-after": "3600"})]
    with pytest.raises(litellm.AIError) as exc:
        ask(images=["/9j/AAAA"])
    assert "photos" in exc.value.message and "1 h" in exc.value.message


def test_no_key_means_a_clear_error_and_no_call(proxy, monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "")
    get_settings.cache_clear()
    with pytest.raises(litellm.AIError) as exc:
        ask()
    assert exc.value.code == "ai_unconfigured" and not proxy.seen


def test_logs_contain_neither_key_nor_course(proxy, caplog):
    caplog.set_level(logging.DEBUG, logger="studoo")
    proxy.replies = [answer(f"échec avec {KEY}", 500)] * 5
    with pytest.raises(litellm.AIError):
        asyncio.run(litellm.chat_json("cours secret de Zoé", SCHEMA))
    text = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("studoo"))
    assert text and KEY not in text and "Zoé" not in text


def test_contacts_and_student_name_are_removed_before_sending(proxy):
    proxy.replies = [answer(GOOD)]
    text = ("Copie de Marie Durand (DURAND Marie), marie.durand@lycee.fr, 06 12 34 56 78. "
            "Marie Curie découvre le radium en 1898 ; 0612345678901 n'est pas un téléphone.")
    asyncio.run(litellm.chat_json(text, SCHEMA, names=["Marie Durand"]))
    sent = body(proxy.seen[0])["messages"][-1]["content"]
    assert "Durand" not in sent and "DURAND" not in sent and "@" not in sent and "06 12" not in sent
    assert "Marie Curie découvre le radium en 1898" in sent and "0612345678901" in sent


def test_app_starts_without_any_azure_variable(monkeypatch):
    for name in ("AZURE_OPENAI_KEY", "AZURE_OPENAI_URL", "SPEECH_KEY", "SPEECH_REGION", "LITELLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    s = Settings(_env_file=None)
    assert s.litellm_base_url == "http://litellm:4000/v1" and s.studoo_text_model == "studoo-texte"
    assert s.studoo_vision_model == "studoo-vision" and s.studoo_transcription_model == "studoo-transcription"
    assert not [f for f in Settings.model_fields if "azure" in f or f.startswith("speech")]
    from fastapi.testclient import TestClient
    from studoo.main import app
    with TestClient(app) as c:
        assert c.get("/api/health").status_code == 200


def test_unknown_model_answered_400_is_a_configuration_problem(proxy):
    proxy.replies = [answer("Invalid model name passed in model=studoo-texte", 400)]
    with pytest.raises(litellm.AIError) as exc:
        ask()
    assert exc.value.code == "ai_unconfigured" and len(proxy.seen) == 1


def test_a_lesson_number_must_be_a_whole_number():
    schema = {"type": "object", "properties": {"source": {"type": "integer"}}, "required": ["source"]}
    assert litellm.problem({"source": 1}, schema) == "" and litellm.problem({"source": 1.0}, schema) == "source"


# ---------- Réponses hors format des modèles gratuits ----------
SLIDE = {"title": "Calcul", "bullets": ["un"], "doodle": "idea", "narration": "On calcule."}
VIDEO = {"title": "Suites", "slides": [SLIDE]}


def cut(value):
    return json.dumps(value, ensure_ascii=False)


@pytest.mark.parametrize("text, expected", [
    (cut(VIDEO).replace('"un"]', '"un",]').replace("}]}", "},]}"), VIDEO),                       # virgules en trop
    (cut(VIDEO)[:-1], VIDEO),                                                                   # accolade finale oubliée
    ("```json\n" + cut(VIDEO)[:-2] + "\n```", VIDEO),                                           # idem, dans un bloc
    (cut(VIDEO).replace("On calcule.", "On\ncalcule."), {**VIDEO, "slides": [{**SLIDE, "narration": "On\ncalcule."}]}),
    ("<think>Je fais {title: ...}</think>" + cut(VIDEO) + " Voilà {fini} !", VIDEO),             # réflexion et texte autour
    (cut({"video": VIDEO}), VIDEO),                                                              # rangé dans un objet de trop
    (cut(VIDEO).replace("On calcule.", r"On calcule \(u_n\) et \frac{1}{2}."),
     {**VIDEO, "slides": [{**SLIDE, "narration": r"On calcule \(u_n\) et \frac{1}{2}."}]}),      # formule LaTeX mal échappée
    (cut({**VIDEO, "slides": [{**SLIDE, "doodle": "plante"}]}), VIDEO),                          # dessin inventé : décor par défaut
    (cut({**VIDEO, "slides": [{**SLIDE, "doodle": "Idea", "bullets": "un"}]}), VIDEO),           # casse, puce seule sans liste
])
def test_repairable_answers_need_no_second_request(proxy, text, expected):
    proxy.replies = [answer(text)]
    assert asyncio.run(litellm.chat_json("Vidéo.", VideoScript.model_json_schema())) == expected
    assert len(proxy.seen) == 1


@pytest.mark.parametrize("given, kind, expected", [
    ("2", {"type": "integer"}, 2), (1.0, {"type": "integer"}, 1), ("2,5", {"type": "number"}, 2.5),
    (3, {"type": "string"}, "3"), ("true", {"type": "boolean"}, True), ("Élève B", {"enum": ["A", "B"]}, "B"),
    ("Définition", {"enum": ["definition", "list"]}, "definition"), (None, {"type": "array", "default": []}, []),
    # Le sens n'est pas deviné : ces valeurs restent fausses et l'IA est redemandée.
    ("partiellement juste", {"enum": ["juste", "partiel"]}, None), ("A et B", {"enum": ["A", "B"]}, None),
    ("deux", {"type": "integer"}, None), (1.5, {"type": "integer"}, None), (None, {"type": "array"}, None),
    (True, {"type": "integer"}, None), ([], {"type": "array", "minItems": 3}, None), (" ", {"type": "string", "minLength": 9}, None),
])
def test_values_are_converted_only_when_the_meaning_is_certain(given, kind, expected):
    schema = {"type": "object", "properties": {"x": kind}, "required": ["x"]}
    value, why = litellm.parse(json.dumps({"x": given}), schema)
    assert (value, why) == (None, "champ « x » absent ou invalide") if expected is None else value == {"x": expected}


def test_cut_answer_is_never_closed_by_hand_and_gets_more_room(proxy):
    long = httpx.Response(200, json={"choices": [{"finish_reason": "length", "message": {"content": cut(GOOD)[:-1]}}]})
    proxy.replies = [long, answer(GOOD)]
    assert ask(max_tokens=1000) == GOOD
    first, second = (body(r)["max_tokens"] for r in proxy.seen)
    assert first < second <= litellm.MOST_TOKENS


def test_second_try_is_simpler_and_says_what_was_wrong(proxy):
    proxy.replies = [answer({"title": "sans les répliques"}), answer(GOOD)]
    assert ask(simple="Consigne courte.") == GOOD
    first, second = (body(r)["messages"] for r in proxy.seen)
    assert first[1]["content"] == "Écris un script." and second[1]["content"] == "Consigne courte."
    assert "champ « lines »" in second[0]["content"] and "$defs" in first[0]["content"] and "$defs" not in second[0]["content"]
    assert '{"title":"…","lines":[{"who":"A"}]}' in first[0]["content"] and '"who":"A"' in second[0]["content"]


def test_plain_text_every_time_fails_cleanly_after_bounded_tries(proxy, caplog):
    caplog.set_level(logging.INFO, logger="studoo")
    proxy.replies = [answer("Désolé, voici le cours secret de Zoé en texte libre.")] * 9
    with pytest.raises(litellm.AIError) as exc:
        ask()
    assert exc.value.code == "ai_bad_output" and len(proxy.seen) == litellm.FORMAT_TRIES == 3
    assert "Zoé" not in caplog.text and "pas de JSON" in caplog.text


def test_the_example_copied_back_is_not_an_answer(proxy):
    proxy.replies = [answer({"title": "…", "lines": [{"who": "A"}]}), answer(GOOD)]
    assert ask() == GOOD and len(proxy.seen) == 2


def test_refused_format_does_not_use_up_the_other_tries(proxy):
    proxy.replies = [answer("json_validate_failed", 400), answer("texte"), answer("texte"), answer(GOOD)]
    assert ask() == GOOD
