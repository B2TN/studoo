"""Client unique de l'IA de Studoo : le serveur LiteLLM d'Emmanuel (réseau Docker privé).

L'API et le serveur de tâches passent tous les deux par ici. Studoo ne connaît que des noms logiques
(« studoo-texte », « studoo-vision », « studoo-transcription ») : c'est LiteLLM qui choisit le fournisseur gratuit
et passe au suivant. Aucun fournisseur payant : quota épuisé = attente courte, puis message clair (ou file d'attente).

Les journaux ne contiennent ni la clé, ni le texte des cours, ni le corps des réponses.
"""
import asyncio
import copy
import json
import logging
import random
import re
import time
import unicodedata

import httpx

from ..config import get_settings

log = logging.getLogger("studoo.litellm")

MAX_TRIES = 4
REASONING_MARGIN = 600  # gpt-oss réfléchit avant d'écrire : ces jetons comptent dans max_tokens
FORMAT_TRIES = 3        # demandes au plus quand la réponse est hors format
MOST_TOKENS = 4500      # réponse coupée : place en plus au nouvel essai, sous la limite par minute de Groq
MAX_STARTS = 10         # endroits où chercher le JSON dans une réponse bavarde
DEFAULT_WAIT = 60       # LiteLLM ne transmet pas toujours le Retry-After du fournisseur
TIMEOUT = 120           # secondes pour une réponse complète


class AIError(Exception):
    """Échec de l'IA, avec un message pour l'élève. `retry_in` > 0 : réessayer plus tard a un sens (secondes)."""

    def __init__(self, code: str, message: str, status: int = 502, retry_in: int = 0):
        super().__init__(message)
        self.code, self.message, self.status, self.retry_in = code, message, status, retry_in


def wait_text(seconds: float) -> str:
    if seconds <= 60:
        return "une minute"
    if seconds < 3600:
        return f"environ {round(seconds / 60)} min"
    return f"environ {round(seconds / 3600)} h"


def saturated(seconds: float, what: str = "Les IA gratuites sont saturées") -> AIError:
    return AIError("ai_saturated", f"{what} : réessaie dans {wait_text(seconds)}.", 429, max(1, round(seconds)))


def unconfigured() -> AIError:
    return AIError("ai_unconfigured", "L'IA de Studoo n'est pas encore configurée sur ce site. Réessaie plus tard.", 503)


def unreachable() -> AIError:
    return AIError("ai_unreachable", "L'IA de Studoo ne répond pas pour l'instant. Réessaie dans quelques minutes.", 502, 120)


EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<!\d)(?:\+33\s?|0)[1-9](?:[ .-]?\d{2}){4}(?!\d)")


def redact(text: str, names: list[str] | None = None) -> str:
    """Retire e-mails, téléphones et le nom complet de l'élève (dans les deux ordres) : inutiles à l'IA.

    Un prénom seul reste : le retirer abîmerait les cours (« Marie Curie » pour une élève prénommée Marie).
    """
    text = PHONE.sub("[téléphone]", EMAIL.sub("[e-mail]", text))
    for name in names or []:
        words = [re.escape(w) for w in name.split()]
        if len(words) >= 2:
            for order in (words, words[::-1]):
                text = re.sub(r"\b" + r"\s+".join(order) + r"\b", "[élève]", text, flags=re.I)
    return text


# ---------- Format des réponses ----------
# Les modèles gratuits de la cascade ne respectent pas toujours le schéma. Trois étapes, sans jamais deviner le sens :
# 1. retrouver et réparer le JSON (_objects) ; 2. convertir les valeurs évidentes (_fit) ; 3. valider (problem).
def _objects(text: str, cut: bool):
    """Objets JSON trouvés dans la réponse, réparés si besoin. `cut` : réponse coupée par la limite, jamais refermée à la main."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).rstrip("` \n")
    # Formules LaTeX : « \( » ou « \frac » est une barre oubliée, pas un échappement JSON.
    text = re.sub(r'\\(["\\/nrt]|u[0-9a-fA-F]{4})|\\', lambda m: m[0] if m[1] else r"\\", text)
    decode = json.JSONDecoder(strict=False).raw_decode  # strict=False : vrais retours à la ligne dans les textes
    for start in [m.start() for m in re.finditer("{", text)][:MAX_STARTS]:
        # Virgule en trop avant } ou ] (hors des textes), puis accolades finales oubliées.
        tidy = re.sub(r'"(?:[^"\\]|\\.)*"|,(?=\s*[}\]])', lambda m: m[0] if m[0] != "," else "", text[start:], flags=re.S)
        for attempt in (text[start:], tidy, "" if cut else _close(tidy)):
            try:
                yield decode(attempt)[0]
                break
            except (ValueError, RecursionError):
                continue


def _close(text: str) -> str:
    """Ajoute les } et ] oubliés à la fin ; un texte coupé en pleine phrase reste tel quel (donc refusé)."""
    missing = []
    for token in re.finditer(r'"(?:[^"\\]|\\.)*"|["{}\[\]]', text, re.S):
        mark = token[0]
        if mark == '"':
            return text
        if mark in "{[":
            missing.append("}" if mark == "{" else "]")
        elif mark in "}]" and (not missing or missing.pop() != mark):
            return text
    return text + "".join(reversed(missing))


def _resolve(schema: dict, defs: dict) -> dict:
    return defs[schema["$ref"].rsplit("/", 1)[-1]] if "$ref" in schema else schema


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold().strip()


def _fit(value, schema: dict, defs: dict):
    """Convertit ce qui ne laisse aucun doute (« 2 » → 2, « Juste » → « juste », champ vide → valeur par défaut du schéma)."""
    schema = _resolve(schema, defs)
    kind = schema.get("type")
    if "enum" in schema:
        if value in schema["enum"]:
            return value
        word = _fold(value) if isinstance(value, str) else ""
        same = [o for o in schema["enum"] if _fold(o) == word or (len(o) == 1 and re.search(rf"\b{_fold(o)}\b", word))]
        return same[0] if len(same) == 1 else schema.get("default", value)
    if kind == "object" and isinstance(value, dict):
        out = dict(value)
        for key, sub in schema.get("properties", {}).items():
            if out.get(key) is not None:
                out[key] = _fit(out[key], sub, defs)
            elif "default" in sub:
                out[key] = copy.deepcopy(sub["default"])
        return out
    if kind == "array" and value is not None:
        return [_fit(v, schema.get("items", {}), defs) for v in (value if isinstance(value, list) else [value])]
    if kind in {"integer", "number"} and isinstance(value, str) and re.fullmatch(r"\s*-?\d+([.,]\d+)?\s*", value):
        value = float(value.replace(",", "."))
    if kind == "integer" and isinstance(value, float) and value.is_integer():
        return int(value)
    if kind == "boolean" and isinstance(value, str):
        return {"true": True, "false": False}.get(_fold(value), value)
    if kind == "string" and isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return value


def problem(value, schema: dict, defs: dict | None = None, path: str = "") -> str:
    """Premier endroit qui ne respecte pas le schéma (« slides[2].title »), ou "". Jamais le contenu : il va dans les journaux."""
    defs = schema.get("$defs", {}) if defs is None else defs
    schema, here = _resolve(schema, defs), path or "réponse"
    if "enum" in schema and value not in schema["enum"]:
        return here
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            return here
        dot = f"{path}." if path else ""
        for key in schema.get("required", []):
            if key not in value:
                return dot + key
        return next(filter(None, (problem(value[k], sub, defs, dot + k)
                                  for k, sub in schema.get("properties", {}).items() if k in value)), "")
    if kind == "array":  # minItems et minLength : seul le vide est refusé, la longueur est l'affaire de l'appelant
        if not isinstance(value, list) or (schema.get("minItems") and not value):
            return here
        return next(filter(None, (problem(v, schema.get("items", {}), defs, f"{path}[{i}]") for i, v in enumerate(value))), "")
    if kind == "integer":  # sert d'indice : 1.0 ne convient pas
        return "" if isinstance(value, int) and not isinstance(value, bool) else here
    if kind == "number":
        return "" if isinstance(value, (int, float)) and not isinstance(value, bool) else here
    if kind == "string":
        return "" if isinstance(value, str) and (value.strip() or not schema.get("minLength")) else here
    return here if kind == "boolean" and not isinstance(value, bool) else ""


def example(schema: dict, defs: dict | None = None):
    """Petit exemple de la forme attendue : les modèles modestes le suivent mieux qu'un schéma."""
    defs = schema.get("$defs", {}) if defs is None else defs
    schema = _resolve(schema, defs)
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type")
    if kind == "object":
        return {k: example(sub, defs) for k, sub in schema.get("properties", {}).items()}
    if kind == "array":
        return [example(schema.get("items", {}), defs)]
    return {"integer": 1, "number": 1, "boolean": True}.get(kind, f"… {schema.get('description', '')}".strip())


def parse(text: str, schema: dict, cut: bool = False) -> tuple[dict | None, str]:
    """Réponse de l'IA → (objet conforme au schéma, "") ou (None, raison sans aucun contenu)."""
    why, model = "", example(schema)
    for found in _objects(text, cut):
        value = _fit(found, schema, schema.get("$defs", {}))
        wrong = problem(value, schema)
        if not wrong and not (value == model and "…" in json.dumps(model, ensure_ascii=False)):
            return value, ""
        why = why or (f"champ « {wrong} » absent ou invalide" if wrong else "exemple recopié")
    return None, "réponse coupée avant la fin" if cut else why or "pas de JSON lisible"


def _mime(image_b64: str) -> str:
    return {"iVBOR": "image/png", "UklGR": "image/webp"}.get(image_b64[:5], "image/jpeg")


def retry_after(res: httpx.Response) -> float | None:
    """Délai demandé : en-tête Retry-After, sinon « Try again in N seconds » du message de LiteLLM."""
    found = re.search(r"try again in (\d+(?:\.\d+)?) ?s", res.text[:2000], re.I)
    for value in (res.headers.get("retry-after"), found and found.group(1)):
        try:
            return max(1.0, float(value))
        except (TypeError, ValueError):
            continue
    return None


async def post(path: str, *, patience: float, what: str = "Les IA gratuites sont saturées", timeout: float = TIMEOUT,
               network_tries: int = 2, **kw) -> httpx.Response:
    """POST vers LiteLLM avec des essais bornés (en nombre ET en durée). Renvoie la réponse 200, 400, 413 ou 422.

    `patience` : attente totale acceptée, en secondes, avant de rendre la main avec AIError.
    """
    s = get_settings()
    if not s.litellm_api_key:
        raise unconfigured()
    url = s.litellm_base_url.rstrip("/") + path
    left, network_errors = patience, 0
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=5)) as client:
        for attempt in range(1, MAX_TRIES + 1):
            try:
                res = await client.post(url, headers={"Authorization": f"Bearer {s.litellm_api_key}"}, **kw)
            except httpx.HTTPError as exc:
                network_errors += 1
                log.warning("LiteLLM injoignable (%s), essai %d", type(exc).__name__, attempt)
                if network_errors >= network_tries:
                    raise unreachable() from None
                await asyncio.sleep(1)
                continue
            # Modèle logique absent de LiteLLM : il répond 400 « Invalid model name », pas toujours 404.
            unknown_model = res.status_code == 400 and "invalid model name" in res.text[:2000].lower()
            if res.status_code in {200, 400, 413, 422} and not unknown_model:
                return res
            log.warning("LiteLLM : HTTP %s, essai %d", res.status_code, attempt)
            if unknown_model or res.status_code in {401, 403, 404}:  # clé refusée ou modèle logique absent : réessayer ne sert à rien
                raise unconfigured()
            if res.status_code == 429:
                asked = retry_after(res)
                wait = asked if asked is not None else 2.0 ** attempt + random.random()
                if wait > left or attempt == MAX_TRIES:
                    raise saturated(asked or DEFAULT_WAIT, what)
            else:  # 5xx : panne passagère
                wait = 2.0 ** attempt + random.random()
                if wait > left or attempt == MAX_TRIES:
                    raise unreachable()
            left -= wait
            await asyncio.sleep(wait)
    raise unreachable()


async def chat_json(prompt: str, schema: dict, *, system: str = "", images: list[str] | None = None,
                    max_tokens: int = 3000, temperature: float = 0.4, patience: float = 20,
                    names: list[str] | None = None, simple: str = "") -> dict:
    """Réponse JSON conforme à `schema`. `images` (base64) : modèle de vision ; sinon modèle de texte.

    Réponse hors format : nouvel essai avec une consigne plus simple (`simple` si l'appelant en donne une, et un exemple à
    la place du schéma), FORMAT_TRIES demandes au plus.
    """
    s = get_settings()
    what = "La lecture des photos est saturée (quota gratuit atteint)" if images else "Les IA gratuites sont saturées"
    compact = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
    shape = "\nExemple de forme, à remplir avec le vrai contenu :\n" + compact(example(schema))
    # Le schéma est toujours rappelé dans la consigne : tous les fournisseurs de la cascade ne lisent pas response_format.
    rules = "Réponds uniquement par un objet JSON (sans texte autour) conforme à ce schéma :\n" + compact(schema) + shape
    body = {
        "model": s.studoo_vision_model if images else s.studoo_text_model,
        "temperature": temperature, "max_tokens": max_tokens + REASONING_MARGIN,
        "response_format": {"type": "json_schema", "json_schema": {"name": "reponse", "schema": schema, "strict": False}},
    }
    started = time.monotonic()
    for attempt in range(1, FORMAT_TRIES + 1):
        content: str | list = redact(prompt, names)
        if images:
            content = [{"type": "text", "text": content}] + [
                {"type": "image_url", "image_url": {"url": f"data:{_mime(img)};base64,{img}"}} for img in images]
        body["messages"] = [{"role": "system", "content": f"{system}\n\n{rules}".strip()}, {"role": "user", "content": content}]
        res = await post("/chat/completions", patience=patience, what=what, json=body)
        if res.status_code != 200 and "response_format" in body:  # format refusé par le fournisseur : la consigne suffit
            del body["response_format"]
            res = await post("/chat/completions", patience=patience, what=what, json=body)
        if res.status_code != 200:
            log.warning("LiteLLM : demande refusée (HTTP %s)", res.status_code)
            raise AIError("ai_error", "L'IA n'a pas pu traiter cette demande. Réessaie avec moins de contenu.")
        try:
            data = res.json()
            choice = data["choices"][0]
            cut = choice.get("finish_reason") == "length"
            value, why = parse(choice["message"]["content"] or "", schema, cut)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            data, cut, value, why = {}, False, None, "réponse vide"
        if value is not None:
            usage = data.get("usage") or {}
            log.info("%s : %s jetons lus, %s écrits, %.1f s", body["model"], usage.get("prompt_tokens"),
                     usage.get("completion_tokens"), time.monotonic() - started)
            return value
        log.warning("%s : réponse hors format, essai %d sur %d (%s)", body["model"], attempt, FORMAT_TRIES, why)
        rules = ("Réponds par UN SEUL objet JSON valide : pas de texte avant ni après, pas de ```.\n"
                 f"Ta réponse précédente était inutilisable : {why}." + shape)
        prompt = simple or prompt
        body["temperature"] = min(temperature, 0.2)
        if cut:
            body["max_tokens"] = max(body["max_tokens"], min(MOST_TOKENS, body["max_tokens"] * 3 // 2))
    raise AIError("ai_bad_output", "Réponse de l'IA illisible. Réessaie.")
