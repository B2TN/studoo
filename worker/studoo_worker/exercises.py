"""Feuilles d'exercices (à partir des cours choisis) et correction d'une copie photographiée.

Types de feuilles (libellés compris des lycéens comme des étudiants, choisis en itération 2) :
- Exercices d'entraînement (= TD) ; Mise en pratique (= TP) ; Contrôle blanc (= DST) ; Questions flash (= QCM).
La longueur est fixée par le type ; la difficulté est au choix (ou progressive). Barème sur 20.

La feuille et la correction sont faites en plusieurs demandes courtes (quota gratuit par minute), puis assemblées.
Correction : les photos sont d'abord recopiées page par page (IA de vision, sinon lecteur local), puis le TEXTE lu est
corrigé, avec une tolérance souple et des points partiels. Un élève qui a choisi Gemini garde la correction directe
sur les photos.
"""
import json
import logging
import re

from studoo.services import sections

from . import queue, writer
from .ocr import read_pages

log = logging.getLogger(__name__)

TYPES = {
    "entrainement": {"label": "Exercices d'entraînement", "short": "TD", "minutes": 45, "exercises": 6,
                     "parts": ["3 exercices d'application simples, chacun avec 1 à 3 questions",
                               "3 exercices plus complets, chacun avec 1 à 3 questions"]},
    "pratique": {"label": "Mise en pratique", "short": "TP", "minutes": 60, "exercises": 3,
                 "parts": ["1 problème concret (situation réelle, données du cours), découpé en 3 à 5 étapes guidées"] * 3},
    "controle": {"label": "Contrôle blanc", "short": "DST", "minutes": 60, "exercises": 5,
                 "parts": ["2 exercices : des questions de cours, puis une application directe",
                           "2 exercices d'application variés", "1 exercice de réflexion, comme en fin de devoir"]},
    "flash": {"label": "Questions flash", "short": "QCM", "minutes": 10, "exercises": 1,
              "parts": ["un seul exercice de 5 questions à choix multiples (4 propositions, une seule bonne réponse)"] * 3},
}
DIFFICULTY = {
    "facile": "facile : applications directes du cours",
    "moyen": "moyenne : il faut combiner deux notions",
    "difficile": "difficile : raisonnements en plusieurs étapes, pièges classiques",
    "progressif": "progressive : les premières questions sont faciles, les dernières difficiles",
}
TOTAL = 20
GROUP_CHARS, GROUP_QUESTIONS = 4000, 6

QUESTION = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "description": "numéro affiché, ex. « 1 », « 2.a »"},
        "statement": {"type": "string"},
        "choices": {"type": "array", "default": [], "items": {"type": "string"}, "description": "propositions d'un QCM, sinon vide"},
        "points": {"type": "number"},
        "answer": {"type": "string", "description": "corrigé détaillé, étape par étape"},
        "short_answer": {"type": "string", "description": "réponse attendue en une ligne (ou la lettre du QCM)"},
        "notion": {"type": "string", "description": "notion du cours travaillée"},
        "source": {"type": "integer", "description": "numéro du cours (1, 2…) d'où vient la notion"},
    },
    "required": ["label", "statement", "choices", "points", "answer", "short_answer", "notion", "source"],
}
SHEET_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "instructions": {"type": "string", "description": "consignes générales, 1 ou 2 phrases"},
        "exercises": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "intro": {"type": "string", "description": "énoncé commun (situation, données), peut être vide"},
                "questions": {"type": "array", "items": QUESTION, "minItems": 1},
            },
            "required": ["title", "intro", "questions"],
        }, "minItems": 1},
    },
    "required": ["title", "instructions", "exercises"],
}
CORRECTION_SCHEMA = {
    "type": "object",
    "properties": {
        "readable": {"type": "boolean", "description": "faux si la photo est illisible ou n'est pas cette copie"},
        "questions": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "label": {"type": "string"},
                "read_answer": {"type": "string", "description": "ce que l'élève a écrit (recopié), vide s'il n'a pas répondu"},
                "points_obtained": {"type": "number"},
                "verdict": {"type": "string", "enum": ["juste", "partiel", "faux", "absent"]},
                "errors": {"type": "array", "default": [], "items": {"type": "string"}},
                "comment": {"type": "string", "description": "une phrase encourageante et utile"},
            },
            "required": ["label", "read_answer", "points_obtained", "verdict", "errors", "comment"],
        }},
        "to_review": {"type": "array", "default": [], "items": {
            "type": "object",
            "properties": {"notion": {"type": "string"}, "why": {"type": "string"}, "source": {"type": "integer"}},
            "required": ["notion", "why", "source"],
        }},
        "general_comment": {"type": "string"},
    },
    "required": ["readable", "questions", "to_review", "general_comment"],
}


def _scale_points(exercises: list[dict]) -> None:
    """Ramène le barème à exactement 20 points (par demi-points)."""
    questions = [q for ex in exercises for q in ex["questions"]]
    raw = [max(0.5, float(q.get("points") or 1)) for q in questions]
    factor = TOTAL / sum(raw)
    scaled = [max(0.5, round(r * factor * 2) / 2) for r in raw]
    scaled[-1] = max(0.5, scaled[-1] + TOTAL - sum(scaled))  # l'arrondi est absorbé par la dernière question
    for q, pts in zip(questions, scaled):
        q["points"] = pts


def relabel(exercises: list[dict], qcm: bool = False) -> None:
    """Numéros UNIQUES (l'IA recommence souvent à « 1 » dans chaque exercice) : « 1 », « 2.a », « 2.b »…
    Pour des questions flash (un seul exercice), simplement 1 à 15."""
    letters = "abcdefghijklmnopqrstuvwxyz"
    for i, ex in enumerate(exercises, 1):
        qs = ex["questions"]
        for j, q in enumerate(qs):
            if qcm or len(exercises) == 1:
                q["label"] = str(j + 1)
            else:
                q["label"] = str(i) if len(qs) == 1 else f"{i}.{letters[j % 26]}"


def _clean_title(title: str, spec: dict) -> str:
    """« Contrôle blanc : Suites » → « Suites » (le type est déjà dans le nom du fichier)."""
    for word in (spec["label"], spec["short"]):
        if title.lower().startswith(word.lower()):
            title = title[len(word):].lstrip(" :—–-")
    return title.strip() or "Révision"


def sheet(payload: dict, report) -> tuple:
    opts = payload["options"]
    kind = opts.get("type", "entrainement")
    spec = TYPES.get(kind, TYPES["entrainement"])
    level = DIFFICULTY.get(opts.get("difficulty", "progressif"), DIFFICULTY["progressif"])
    sources = payload["sources"]
    parts = spec["parts"]
    texts, cut = sections.slices(sources, len(parts))
    if cut:
        payload["notice"] = sections.CUT_NOTICE
    docs, exercises = [], []
    for i, brief in enumerate(parts):
        report(10 + 75 * i / len(parts), f"Écriture de la feuille par l'IA ({i + 1}/{len(parts)})")
        asked = "\n".join(f"- {q['statement'][:120]}" for ex in exercises for q in ex["questions"])
        doc = queue.step(payload, f"feuille{i}", lambda: writer.write(
            texts[i] + "\n\n"
            f"Écris la partie {i + 1} sur {len(parts)} d'une feuille « {spec['label']} » ({spec['short']}) sur ces cours : {brief}.\n"
            + (f"Questions déjà posées (ne les répète pas) :\n{asked}\n" if asked else "") +
            f"Durée pour l'élève : {spec['minutes'] // len(parts)} minutes. Difficulté {level} (sur l'ensemble des parties).\n"
            "Règles : n'utilise QUE les notions de ces cours (aucune notion extérieure) ; énoncés clairs, adaptés à un "
            "lycéen comme à un étudiant ; chaque question a un barème (« points »), un corrigé détaillé et la réponse "
            "attendue en une ligne ; indique la notion travaillée et le numéro du cours d'où elle vient. "
            "Pour un QCM, mets 4 propositions dans « choices » et la lettre (A, B, C ou D) dans « short_answer » ; "
            "sinon « choices » est vide. Les réponses de l'élève seront écrites à la main sur papier. "
            "Le titre nomme le sujet des cours, sans numéro de partie.",
            SHEET_SCHEMA, gemini_key=payload.get("gemini_key", ""), temperature=0.5, name=payload.get("name", "")))
        docs.append(doc)
        exercises += [ex for ex in doc["exercises"] if ex.get("questions")]
    report(85, "Barème et corrigé")
    if not exercises:
        raise writer.WriterError("L'IA n'a pas écrit d'exercice : réessaie avec d'autres cours.")
    if kind == "flash":  # questions flash : une seule liste de 15
        exercises = [{**exercises[0], "questions": [q for ex in exercises for q in ex["questions"]]}]
    relabel(exercises, qcm=kind == "flash")
    _scale_points(exercises)
    title = _clean_title(docs[0]["title"], spec)
    refs = [{"id": s.get("id", ""), "title": s["title"], "chapter_id": s.get("chapter_id", "")} for s in sources]
    out = {
        "version": 1, "type": kind, "type_label": spec["label"], "type_short": spec["short"],
        "difficulty": opts.get("difficulty", "progressif"), "title": title, "instructions": docs[0]["instructions"],
        "duration_minutes": spec["minutes"], "total": TOTAL, "exercises": exercises, "sources": refs,
    }
    name = f"{spec['label']} — {title}"[:110].replace("/", "-") + ".json"
    return (json.dumps(out, ensure_ascii=False).encode(), name, "application/json", "exercices",
            {"sheetType": kind, "total": str(TOTAL)})


def _sheet_for_grading(doc: dict, exercises: list[dict]) -> str:
    lines = [f"Feuille : {doc['title']} ({doc.get('type_label', '')}), notée sur {doc.get('total', TOTAL)}."]
    for ex in exercises:
        lines.append(f"\n## {ex['title']}\n{ex.get('intro', '')}")
        for q in ex["questions"]:
            choices = " | ".join(q.get("choices") or [])
            lines.append(f"- Question {q['label']} ({q['points']} pts, notion : {q.get('notion', '')}, cours n°{q.get('source', 1)}) : "
                         f"{q['statement']}" + (f"\n  Propositions : {choices}" if choices else "")
                         + f"\n  Réponse attendue : {q['short_answer']}\n  Corrigé : {q['answer']}")
    return "\n".join(lines)


def _key(label: str) -> str:
    """« Question 2.a », « Q2a », « 2 a) » → « 2a » : l'IA ne recopie pas toujours le numéro à l'identique."""
    label = re.sub(r"^\s*(question|exercice|ex\.?|q)\s*", "", str(label).lower())
    return re.sub(r"[^0-9a-z]", "", label)


def _groups(doc: dict) -> list[list[dict]]:
    """Exercices regroupés pour tenir, avec la copie, dans une demande (GROUP_CHARS de sujet et de corrigé, 6 questions)."""
    groups: list[list[dict]] = []
    size = count = 0
    for ex in doc["exercises"]:
        for start in range(0, len(ex["questions"]), GROUP_QUESTIONS):  # QCM de 15 questions : trois demandes
            part = {**ex, "questions": ex["questions"][start:start + GROUP_QUESTIONS]}
            chars = len(_sheet_for_grading(doc, [part]))
            if not groups or size + chars > GROUP_CHARS or count + len(part["questions"]) > GROUP_QUESTIONS:
                groups.append([])
                size = count = 0
            groups[-1].append(part)
            size += chars
            count += len(part["questions"])
    return groups


def correct(payload: dict, report) -> tuple:
    doc = json.loads(payload["sources"][0]["text"])
    labels = [q["label"] for ex in doc["exercises"] for q in ex["questions"]]
    if len(set(labels)) != len(labels):  # ancienne feuille aux numéros en double
        relabel(doc["exercises"], qcm=doc.get("type") == "flash")
    key = payload.get("gemini_key", "")
    rules = (
        "Corrige la copie d'un élève pour ces exercices. Barème : celui de chaque question.\n"
        "Tolérance SOUPLE : accepte les formulations équivalentes, les fautes d'orthographe, les notations différentes "
        "et les arrondis raisonnables ; donne des points PARTIELS quand la démarche est juste mais le résultat faux, "
        "ou quand la réponse est incomplète. Une question sans réponse est « absent » (0 point).\n"
        "Pour chaque question (champ « label » = son numéro EXACT sur la feuille, par ex. « 2.a », sans le mot « Question ») : "
        "recopie la réponse lue, les points obtenus (jamais plus que le barème), le verdict, "
        "les erreurs précises (vide si tout est juste) et un commentaire court et bienveillant.\n"
        "Puis liste les notions du cours à revoir (avec le numéro du cours) et un commentaire général encourageant.\n"
        "Si la copie est illisible ou ne correspond pas à la feuille, mets readable = false.\n"
        "Écris erreurs, commentaires et notions à revoir en TUTOYANT l'élève (« tu as… », « revois… »).\n\n"
    )
    result, read_by = None, "ia"
    if key:  # Gemini, choisi par l'élève, lit les photos et corrige d'un coup
        report(15, "Lecture et correction de ta copie")
        try:
            result = writer.gemini(key, rules + _sheet_for_grading(doc, doc["exercises"])
                                   + "\n\nLa copie de l'élève est sur les photos jointes.", CORRECTION_SCHEMA, 6000, 0.2,
                                   payload["images"])
        except Exception as exc:  # noqa: BLE001 - quota de l'élève épuisé… : IA de Studoo
            log.warning("Correction par Gemini impossible (%s) : IA de Studoo", type(exc).__name__)
            payload["gemini_key"] = ""
    if result is None:
        pages, local = read_pages(payload, report, 10, 45)
        read_by = "lecteur local" if local else "ia"
        copy = "\n\n---\n\n".join(pages)
        found, groups = [], _groups(doc)
        for i, group in enumerate(groups):
            report(55 + 35 * i / len(groups), "Correction de ta copie")
            found.append(queue.step(payload, f"correction{i}", lambda: writer.write(
                rules + _sheet_for_grading(doc, group)
                + "\n\nTexte lu sur la copie entière (lecture automatique, peut contenir des erreurs ; corrige seulement les "
                "questions ci-dessus) :\n" + copy, CORRECTION_SCHEMA, temperature=0.2, name=payload.get("name", ""))))
        result = {
            "readable": bool(copy.strip()) and any(r["readable"] for r in found),
            "questions": [q for r in found for q in r["questions"]],
            "to_review": list({r["notion"].lower(): r for f in found for r in f["to_review"]}.values()),
            "general_comment": " ".join(dict.fromkeys(f["general_comment"].strip() for f in found if f["general_comment"].strip())),
        }
    report(90, "Calcul de la note")
    by_label = {q["label"]: q for ex in doc["exercises"] for q in ex["questions"]}
    by_key = {_key(label): label for label in by_label}
    questions = []
    for q in result["questions"]:
        label = by_key.get(_key(q.get("label", "")))
        if not label or label in {x["label"] for x in questions}:
            continue
        q["label"] = label
        expected = by_label[label]
        q["points_max"] = expected["points"]
        q["points_obtained"] = max(0.0, min(float(q.get("points_obtained") or 0), float(expected["points"])))
        questions.append(q)
    seen = {q["label"] for q in questions}
    for label, expected in by_label.items():  # question oubliée par l'IA : comptée absente, jamais inventée
        if label not in seen:
            questions.append({"label": label, "read_answer": "", "points_obtained": 0.0, "points_max": expected["points"],
                              "verdict": "absent", "errors": [], "comment": "Pas de réponse trouvée sur la copie."})
    order = list(by_label)
    questions.sort(key=lambda q: order.index(q["label"]))
    total = float(doc.get("total", TOTAL))
    grade = round(sum(q["points_obtained"] for q in questions) * 2) / 2
    sources = doc.get("sources", [])
    review = []
    for r in result["to_review"]:
        ref = sources[r["source"] - 1] if 1 <= int(r.get("source") or 0) <= len(sources) else {}
        review.append({"notion": r["notion"], "why": r["why"], "source_id": ref.get("id", ""),
                       "source_title": ref.get("title", ""), "chapter_id": ref.get("chapter_id", "")})
    out = {
        "version": 1, "sheet_id": payload["options"].get("sheet_id", ""), "sheet_title": doc["title"],
        "readable": bool(result.get("readable", True)), "grade": grade, "total": total, "questions": questions,
        "to_review": review, "general_comment": result.get("general_comment", ""), "read_by": read_by,
    }
    name = f"Correction — {doc['title']}"[:110].replace("/", "-") + ".json"
    return (json.dumps(out, ensure_ascii=False).encode(), name, "application/json", "correction",
            {"sheetId": out["sheet_id"], "grade": f"{grade:g}/{total:g}"})
