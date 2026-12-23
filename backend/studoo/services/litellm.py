"""Client unique de l'IA de Studoo : le serveur LiteLLM d'Emmanuel (réseau Docker privé).

L'API et le serveur de tâches passent tous les deux par ici. Studoo ne connaît que des noms logiques
(« studoo-texte », « studoo-vision », « studoo-transcription ») : c'est LiteLLM qui choisit le fournisseur gratuit
et passe au suivant. Aucun fournisseur payant : quota épuisé = attente courte, puis message clair (ou file d'attente).

Les journaux ne contiennent ni la clé, ni le texte des cours, ni le corps des réponses.
"""
import asyncio
import json
import logging
import random
import re
import time

import httpx

from ..config import get_settings

log = logging.getLogger("studoo.litellm")

MAX_TRIES = 4
REASONING_MARGIN = 600  # gpt-oss réfléchit avant d'écrire : ces jetons comptent dans max_tokens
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


def conforms(value, schema: dict, defs: dict | None = None) -> bool:
    """Vérifie l'essentiel du schéma (types, champs obligatoires, énumérations) : les modèles de secours de la
    cascade ne garantissent pas le format demandé."""
    defs = schema.get("$defs", {}) if defs is None else defs
    if "$ref" in schema:
        return conforms(value, defs[schema["$ref"].rsplit("/", 1)[-1]], defs)
    if "enum" in schema and value not in schema["enum"]:
        return False
    kind = schema.get("type")
    if kind == "object":
        return (isinstance(value, dict) and all(k in value for k in schema.get("required", []))
                and all(conforms(value[k], sub, defs) for k, sub in schema.get("properties", {}).items() if k in value))
    if kind == "array":
        return isinstance(value, list) and all(conforms(v, schema.get("items", {}), defs) for v in value)
    if kind == "integer":  # sert d'indice : 1.0 ne convient pas
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    expected = {"string": str, "boolean": bool}.get(kind)
    return expected is None or isinstance(value, expected)


def _parse(text: str, schema: dict):
    """JSON de la réponse (même entouré de texte ou de ```), ou None s'il est illisible ou hors format."""
    start, end = text.find("{"), text.rfind("}")
    try:
        value = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return value if conforms(value, schema) else None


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
                    names: list[str] | None = None) -> dict:
    """Réponse JSON conforme à `schema`. `images` (base64) : modèle de vision ; sinon modèle de texte."""
    s = get_settings()
    prompt = redact(prompt, names)
    content: str | list = prompt
    what = "Les IA gratuites sont saturées"
    if images:
        what = "La lecture des photos est saturée (quota gratuit atteint)"
        content = [{"type": "text", "text": prompt}] + [
            {"type": "image_url", "image_url": {"url": f"data:{_mime(img)};base64,{img}"}} for img in images]
    # Le schéma est toujours rappelé dans la consigne : tous les fournisseurs de la cascade ne lisent pas response_format.
    rules = (f"{system}\n\n" if system else "") + (
        "Réponds uniquement par un objet JSON (sans texte autour) conforme à ce schéma :\n"
        + json.dumps(schema, ensure_ascii=False, separators=(",", ":")))
    body = {
        "model": s.studoo_vision_model if images else s.studoo_text_model,
        "temperature": temperature, "max_tokens": max_tokens + REASONING_MARGIN,
        "messages": [{"role": "system", "content": rules}, {"role": "user", "content": content}],
        "response_format": {"type": "json_schema", "json_schema": {"name": "reponse", "schema": schema, "strict": False}},
    }
    started, unreadable = time.monotonic(), 0
    for _ in range(3):  # au plus : refus du format, puis une réponse illisible, puis la bonne
        res = await post("/chat/completions", patience=patience, what=what, json=body)
        if res.status_code != 200:
            if "response_format" not in body:
                log.warning("LiteLLM : demande refusée (HTTP %s)", res.status_code)
                raise AIError("ai_error", "L'IA n'a pas pu traiter cette demande. Réessaie avec moins de contenu.")
            del body["response_format"]
            continue
        try:
            data = res.json()
            value = _parse(data["choices"][0]["message"]["content"] or "", schema)
        except (KeyError, IndexError, TypeError, ValueError):
            data, value = {}, None
        if value is not None:
            usage = data.get("usage") or {}
            log.info("%s : %s jetons lus, %s écrits, %.1f s", body["model"], usage.get("prompt_tokens"),
                     usage.get("completion_tokens"), time.monotonic() - started)
            return value
        log.warning("%s : réponse illisible ou hors format", body["model"])
        unreadable += 1
        if unreadable > 1:
            break
    raise AIError("ai_bad_output", "Réponse de l'IA illisible. Réessaie.")
