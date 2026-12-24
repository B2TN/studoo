"""Découpage des cours longs en sections compatibles avec le quota gratuit (≈ 8 000 jetons par minute)."""
from studoo.services import sections

LONG = "\n\n".join(f"Paragraphe {i} : " + "la suite géométrique est multipliée par la raison. " * 6 for i in range(100))


def test_short_course_is_given_whole_to_every_section():
    parts, cut = sections.slices([{"title": "Suites", "text": "Cours court."}], 3)
    assert len(parts) == 3 and len(set(parts)) == 1 and not cut
    assert "=== COURS 1 : Suites ===" in parts[0] and "Cours court." in parts[0]


def test_long_course_is_split_in_order_without_loss_and_under_the_limit():
    sources = [{"title": "Un", "text": LONG[:12000]}, {"title": "Deux", "text": LONG[12000:22000]}]
    parts, cut = sections.slices(sources, 3)
    assert len(parts) == 3 and not cut
    assert all(len(p) <= sections.SECTION_CHARS + 600 for p in parts)
    numbers = [int(x.split(" ")[0]) for x in "".join(parts).split("Paragraphe ")[1:]]
    assert numbers == sorted(numbers) and "=== COURS 2 : Deux ===" in parts[-1] and "COURS 2" not in parts[0]
    squash = lambda t: "".join(t.split())  # noqa: E731
    body = "".join(line for p in parts for line in p.splitlines() if not line.startswith("==="))
    assert squash(body) == squash(LONG[:22000])


def test_too_long_courses_are_all_represented_and_the_cut_is_reported():
    sources = [{"title": "Énorme", "text": LONG * 4}, {"title": "Petit", "text": "Notion importante. " * 60}]
    parts, cut = sections.slices(sources, 2)
    assert cut and "COURS 1" in parts[0] and "COURS 2 : Petit" in parts[-1]
    assert sum(map(len, parts)) <= 2 * (sections.SECTION_CHARS + 600)


def test_text_without_any_line_break_is_still_split():
    parts, _ = sections.slices([{"title": "Bloc", "text": "x" * 15000}], 2)
    assert "".join(parts).count("x") == 15000 and max(map(len, parts)) <= sections.SECTION_CHARS + 600


def test_needed_sections():
    assert [sections.needed([{"title": "", "text": "x" * n}], 3) for n in (10, 8000, 8001, 99999)] == [1, 1, 2, 3]


def test_partial_sheets_are_merged_into_one():
    part = lambda n: {"title": f"T{n}", "subtitle": "s", "mnemonic": "" if n == 1 else "truc",  # noqa: E731
                      "sections": [{"heading": f"H{n}{i}", "color": "yellow", "blocks": []} for i in range(3)],
                      "key_points": ["commun", f"p{n}a", f"p{n}b", f"p{n}c"],
                      "quiz": [{"question": f"q{n}{i}", "answer": ""} for i in range(4)]}
    out = sections.merge_fiches([part(1), part(2), part(3)])
    assert out["title"] == "T1" and out["mnemonic"] == "truc" and len(out["sections"]) == 9
    assert out["key_points"].count("commun") == 1 and len(out["key_points"]) == 7
    assert {q["question"][:2] for q in out["quiz"]} == {"q1", "q2", "q3"} and len(out["quiz"]) == 6
    assert len({s["color"] for s in out["sections"][:6]}) == 6  # couleurs différentes après assemblage
