"""Découpage du travail en sections : une demande = un morceau de cours + une réponse courte.

L'offre gratuite de Groq accepte ≈ 8 000 jetons par minute, demande et réponse comprises : un gros appel serait refusé.
Une section ≈ 8 000 caractères de cours (≈ 2 500 jetons) + consigne et schéma + ≈ 3 000 jetons de réponse.
"""
from itertools import zip_longest

SECTION_CHARS = 8000
CUT_NOTICE = "Tes cours sont très longs : seul le début de chacun a été utilisé. Choisis moins de cours pour tout couvrir."
COLORS = ["yellow", "pink", "green", "blue", "orange", "lilac"]


def needed(sources: list[dict], most: int) -> int:
    """Nombre de sections utiles pour lire tous les cours, au plus `most`."""
    total = sum(len(s["text"]) for s in sources)
    return min(most, max(1, -(-total // SECTION_CHARS)))


def _cut(text: str, size: int) -> int:
    """Où couper `text` vers `size` : fin de paragraphe, de ligne ou de phrase si elle n'est pas trop loin."""
    if len(text) <= size:
        return len(text)
    for mark in ("\n\n", "\n", ". ", " "):
        at = text.rfind(mark, int(size * 0.7), size)
        if at > 0:
            return at + len(mark)
    return size


def slices(sources: list[dict], n: int) -> tuple[list[str], bool]:
    """Répartit les cours, dans l'ordre, entre `n` sections. Renvoie (textes, cours raccourcis ?).

    Cours courts : chaque section les reçoit en entier. Cours trop longs : le début de CHAQUE cours est gardé
    (proportionnellement à sa longueur) plutôt que d'oublier les derniers.
    """
    head = lambda i: f"=== COURS {i + 1} : {sources[i]['title']} ===\n"  # noqa: E731
    texts = [s["text"] for s in sources]
    total, budget = sum(map(len, texts)), n * SECTION_CHARS
    if total <= SECTION_CHARS:
        return ["\n\n".join(head(i) + t for i, t in enumerate(texts))] * n, False
    cut = total > budget
    if cut:
        texts = [t[:_cut(t, max(200, len(t) * budget // total))] for t in texts]
    parts, todo = [], [(i, t) for i, t in enumerate(texts) if t.strip()]
    for k in range(n):
        left = sum(len(t) for _, t in todo)
        room = -(-left // (n - k))
        # La coupe se fait AVANT la taille visée : la dernière section reprend le reste, d'où la petite avance.
        room = min(SECTION_CHARS, int(room * 1.1) + 1) if k < n - 1 else left
        out = []
        while todo and room > 0:
            i, text = todo[0]
            if len(text) > room and room < 300 and out:
                break
            at = _cut(text, room)
            out.append(head(i) + text[:at])
            room -= at
            todo[0] = (i, text[at:])
            if not todo[0][1].strip():
                todo.pop(0)
        parts.append("\n\n".join(out) or parts[-1])
    return parts, cut


def fiche_prompt(source: str, course: str, chapter: str, part: int, parts: int) -> str:
    count = "2 à 6 sections" if parts == 1 else "2 ou 3 sections"
    where = "" if parts == 1 else f"Ceci est la partie {part + 1} sur {parts} des cours : ne traite que ce qu'elle contient.\n"
    return (
        "DOCUMENTS DE COURS (seule source autorisée) :\n\n" + source + "\n\n"
        f"Crée une fiche de révision claire et visuelle à partir de ces documents.\n{where}"
        f"Cours : {course or 'non précisé'} · Chapitre : {chapter or 'non précisé'}.\n"
        f"- {count}, chacune avec une couleur de surligneur différente.\n"
        "- Utilise les types de blocs : définition, formule, liste, exemple, attention (warning), astuce (tip), date.\n"
        "- Phrases courtes, vocabulaire du cours, rien d'inventé.\n"
        "- Quiz : questions dont la réponse est dans les documents."
    )


def merge_fiches(parts: list[dict]) -> dict:
    """Assemble les fiches partielles : titre de la première, points clés et quiz pris à tour de rôle."""
    if len(parts) == 1:
        return parts[0]
    turns = lambda field: [x for row in zip_longest(*(p[field] for p in parts)) for x in row if x]  # noqa: E731
    found = [s for p in parts for s in p["sections"]]
    return {
        **parts[0],
        "sections": [{**s, "color": COLORS[i % len(COLORS)]} for i, s in enumerate(found)],
        "key_points": list(dict.fromkeys(turns("key_points")))[:7],
        "quiz": turns("quiz")[:6],
        "mnemonic": next((p["mnemonic"] for p in parts if p.get("mnemonic")), ""),
    }
