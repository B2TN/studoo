"""Feuilles d'exercices et correction de copie (itération 2, construites en itération 4)."""
import json

import pytest

from studoo.services import litellm
from studoo_worker import exercises, ocr, pipelines, writer

SOURCES = [{"title": "Suites", "text": "Une suite géométrique…", "id": "f1", "chapter_id": "c1"},
           {"title": "Limites", "text": "La limite d'une suite…", "id": "f2", "chapter_id": "c2"}]


def one_part(monkeypatch):
    """Feuille écrite en une seule partie : les tests ci-dessous vérifient l'assemblage, pas le découpage."""
    for kind in ("controle", "entrainement"):
        monkeypatch.setitem(exercises.TYPES, kind, {**exercises.TYPES[kind], "parts": ["2 exercices"]})


def fake_sheet():
    q = lambda label, pts, src: {"label": label, "statement": "Calcule u3.", "choices": [], "points": pts,  # noqa: E731
                                 "answer": "u3 = 8", "short_answer": "8", "notion": "suite géométrique", "source": src}
    return {"title": "Suites et limites", "instructions": "Justifie tes réponses.",
            "exercises": [{"title": "Exercice 1", "intro": "", "questions": [q("1.a", 3, 1), q("1.b", 4, 1)]},
                          {"title": "Exercice 2", "intro": "u0 = 1", "questions": [q("2", 6, 2)]}]}


def test_sheet_is_built_from_the_courses_with_a_barème_on_20(monkeypatch):
    one_part(monkeypatch)
    seen = {}

    def write(prompt, schema, **kw):
        seen["prompt"] = prompt
        return fake_sheet()

    monkeypatch.setattr(writer, "write", write)
    data, name, mime, kind, props = exercises.sheet(
        {"sources": SOURCES, "options": {"type": "controle", "difficulty": "progressif"}}, lambda p, s: None)
    doc = json.loads(data)
    assert kind == "exercices" and name == "Contrôle blanc — Suites et limites.json" and props["sheetType"] == "controle"
    assert "COURS 1 : Suites" in seen["prompt"] and "QUE les notions de ces cours" in seen["prompt"]
    points = [q["points"] for ex in doc["exercises"] for q in ex["questions"]]
    assert sum(points) == 20 and all(p >= 0.5 for p in points)
    assert doc["type_label"] == "Contrôle blanc" and doc["sources"][1] == {"id": "f2", "title": "Limites", "chapter_id": "c2"}
    assert [q["label"] for ex in doc["exercises"] for q in ex["questions"]] == ["1.a", "1.b", "2"]


def test_question_numbers_are_unique_and_title_not_repeated(monkeypatch):
    one_part(monkeypatch)
    raw = fake_sheet()
    raw["title"] = "Contrôle blanc : Suites"
    for ex in raw["exercises"]:
        for q in ex["questions"]:
            q["label"] = "1"  # l'IA recommence à 1 dans chaque exercice
    monkeypatch.setattr(writer, "write", lambda *a, **k: raw)
    data, name, *_ = exercises.sheet({"sources": SOURCES, "options": {"type": "controle"}}, lambda p, s: None)
    doc = json.loads(data)
    assert name == "Contrôle blanc — Suites.json" and doc["title"] == "Suites"
    assert [q["label"] for ex in doc["exercises"] for q in ex["questions"]] == ["1.a", "1.b", "2"]


def test_sheet_is_written_in_parts_then_merged(monkeypatch):
    prompts = []

    def write(prompt, schema, **kw):
        prompts.append(prompt)
        return fake_sheet()

    monkeypatch.setattr(writer, "write", write)
    data, *_ = exercises.sheet({"sources": SOURCES, "options": {"type": "flash"}}, lambda p, s: None)
    doc = json.loads(data)
    assert len(prompts) == 3 and "Questions déjà posées" in prompts[1] and "Questions déjà posées" not in prompts[0]
    questions = [q for ex in doc["exercises"] for q in ex["questions"]]
    assert len(doc["exercises"]) == 1 and [q["label"] for q in questions] == [str(i) for i in range(1, 10)]
    assert sum(q["points"] for q in questions) == 20


@pytest.fixture
def sheet_doc(monkeypatch):
    one_part(monkeypatch)
    monkeypatch.setattr(writer, "write", lambda *a, **k: fake_sheet())
    data, *_ = exercises.sheet({"sources": SOURCES, "options": {"type": "controle"}}, lambda p, s: None)
    return json.loads(data)


def copy(doc, **over):
    return {"sources": [{"title": "Feuille", "text": json.dumps(doc)}], "images": ["aW1n"], "options": {"sheet_id": "s1"}, **over}


GRADED = {"readable": True, "general_comment": "Bon travail !",
          "questions": [
              {"label": "1.a", "read_answer": "8", "points_obtained": 5, "verdict": "juste", "errors": [], "comment": "Bravo"},
              {"label": "Question 2", "read_answer": "u = 2", "points_obtained": 2, "verdict": "partiel",
               "errors": ["Résultat faux"], "comment": "La démarche est bonne"}],
          "to_review": [{"notion": "limite d'une suite", "why": "confusion", "source": 2}]}


def test_correction_reads_each_photo_then_grades_the_text_softly(monkeypatch, sheet_doc):
    calls = []

    def write(prompt, schema, **kw):
        calls.append(kw.get("images"))
        if kw.get("images"):
            return {"text": "1.a) u3 = 8"}
        assert "Tolérance SOUPLE" in prompt and "Réponse attendue : 8" in prompt and "1.a) u3 = 8" in prompt
        return GRADED

    monkeypatch.setattr(writer, "write", write)
    data, name, mime, kind, props = exercises.correct(copy(sheet_doc), lambda p, s: None)
    doc = json.loads(data)
    assert calls == [["aW1n"], None] and kind == "correction" and props["sheetId"] == "s1" and doc["read_by"] == "ia"
    by = {q["label"]: q for q in doc["questions"]}
    pts = {q["label"]: q["points"] for ex in sheet_doc["exercises"] for q in ex["questions"]}
    assert by["1.a"]["points_obtained"] == pts["1.a"]  # jamais plus que le barème
    assert by["1.b"]["verdict"] == "absent" and by["1.b"]["points_obtained"] == 0  # oubliée par l'IA : absente
    assert doc["grade"] == pts["1.a"] + 2 and doc["total"] == 20
    assert doc["to_review"][0]["source_id"] == "f2" and doc["to_review"][0]["chapter_id"] == "c2"


def test_correction_falls_back_to_the_local_reader_without_vision(monkeypatch, sheet_doc):
    def write(prompt, schema, **kw):
        if kw.get("images"):
            raise litellm.saturated(3600)
        assert "u3 = 8" in prompt
        return {"readable": True, "general_comment": "", "questions": [], "to_review": []}

    monkeypatch.setattr(writer, "write", write)
    monkeypatch.setattr(ocr, "read_page", lambda image: "u3 = 8")
    doc = json.loads(exercises.correct(copy(sheet_doc), lambda p, s: None)[0])
    assert doc["read_by"] == "lecteur local" and doc["grade"] == 0 and len(doc["questions"]) == 3


def test_student_who_chose_gemini_keeps_the_direct_correction(monkeypatch, sheet_doc):
    monkeypatch.setattr(writer, "write", lambda *a, **k: pytest.fail("LiteLLM ne doit pas être appelé"))
    monkeypatch.setattr(writer, "gemini", lambda key, prompt, schema, tokens, temp, images: GRADED)
    assert json.loads(exercises.correct(copy(sheet_doc, gemini_key="cle"), lambda p, s: None)[0])["grade"] > 0


def test_long_sheets_are_graded_in_groups_without_losing_a_question(sheet_doc):
    many = {**sheet_doc, "exercises": [{"title": "QCM", "intro": "", "questions": [
        {**sheet_doc["exercises"][0]["questions"][0], "label": str(i)} for i in range(15)]}]}
    groups = exercises._groups(many)
    assert [q["label"] for g in groups for ex in g for q in ex["questions"]] == [str(i) for i in range(15)]
    assert len(groups) == 3 and {"exercices", "correction"} <= set(pipelines.PIPELINES)


def test_usual_slips_of_free_models_do_not_reject_a_whole_sheet_or_correction():
    raw = fake_sheet()
    raw["exercises"][0]["questions"][0].update(choices=None, points="3", source="1", label=1)
    doc, why = litellm.parse(json.dumps(raw), exercises.SHEET_SCHEMA)
    question = doc["exercises"][0]["questions"][0]
    assert why == "" and question["choices"] == [] and question["points"] == 3 and question["source"] == 1
    done = {"label": "1", "read_answer": "8", "points_obtained": "1,5", "verdict": "Juste", "errors": None, "comment": "Bien."}
    raw = {"readable": True, "questions": [done], "to_review": None, "general_comment": "Continue."}
    out, why = litellm.parse(json.dumps(raw), exercises.CORRECTION_SCHEMA)
    assert why == "" and out["questions"][0] | {"points_obtained": 1.5, "verdict": "juste", "errors": []} == out["questions"][0]
    # Une note ou un verdict ambigu n'est jamais deviné.
    for wrong in ({"verdict": "partiellement juste"}, {"points_obtained": "1 ou 2"}, {"points_obtained": None}):
        assert litellm.parse(json.dumps({**raw, "questions": [{**done, **wrong}]}), exercises.CORRECTION_SCHEMA)[0] is None
    assert litellm.parse(json.dumps({**raw, "questions": None}), exercises.CORRECTION_SCHEMA)[0] is None
