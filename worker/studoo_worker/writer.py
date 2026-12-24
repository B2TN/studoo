"""Écriture des textes (scripts, fiches, exercices) et lecture des photos par une IA, au format JSON demandé.

1. SEULEMENT si l'élève a choisi Gemini pour ce type de génération (Réglages) : Gemini avec SA clé ;
2. sinon, ou si Gemini échoue : les IA gratuites, par le serveur LiteLLM (studoo.services.litellm).
IA saturées ou injoignables : AIError avec `retry_in` → la tâche attend dans la file (voir queue.postpone).
Les journaux ne contiennent jamais le texte des cours ni les clés.
"""
import asyncio
import logging

import httpx

from studoo.services import litellm

from . import settings

log = logging.getLogger(__name__)
PATIENCE = 90  # secondes : laisse repartir le quota « par minute » avant de remettre la tâche en file

GROUNDING = (
    "Tu es un professeur bienveillant qui écrit en français. Règle absolue : tu utilises UNIQUEMENT "
    "les informations des documents de cours fournis. Tu n'ajoutes aucun fait, date, exemple ou chiffre "
    "absent des documents. Si une information manque, tu ne l'inventes pas."
)


class WriterError(RuntimeError):
    pass


def gemini(key: str, prompt: str, schema: dict, max_tokens: int, temperature: float,
            images: list[str] | None = None) -> dict:
    url = f"{settings.GEMINI_URL}/{settings.GEMINI_TEXT_MODEL}:generateContent"
    parts = [{"text": prompt}] + [{"inlineData": {"mimeType": "image/jpeg", "data": img}} for img in images or []]
    body = {
        "systemInstruction": {"parts": [{"text": GROUNDING}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens,
                             "responseMimeType": "application/json", "responseJsonSchema": schema},
    }
    with httpx.Client(timeout=180) as client:
        res = client.post(url, json=body, headers={"x-goog-api-key": key})
    res.raise_for_status()
    parts = res.json()["candidates"][0]["content"]["parts"]
    log.info("Gemini (clé de l'élève) : réponse reçue")
    value, why = litellm.parse("".join(p.get("text", "") for p in parts), schema)
    if value is None:
        raise WriterError(f"Réponse de Gemini inutilisable : {why}")
    return value


def _why(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__


def write(prompt: str, schema: dict, *, gemini_key: str = "", max_tokens: int = 3000, temperature: float = 0.6,
          images: list[str] | None = None, name: str = "", patience: float = PATIENCE, simple: str = "") -> dict:
    """Renvoie le JSON écrit par l'IA. `images` : photos en base64. `name` : nom de l'élève, retiré du texte envoyé.
    `simple` : consigne plus courte pour les nouveaux essais, si la réponse est hors format."""
    if gemini_key:  # choix explicite de l'élève
        try:
            return gemini(gemini_key, prompt, schema, max_tokens, temperature, images)
        except Exception as exc:  # noqa: BLE001
            log.warning("Gemini (clé de l'élève) indisponible (%s) : IA de Studoo", _why(exc))
    return asyncio.run(litellm.chat_json(prompt, schema, system=GROUNDING, images=images, max_tokens=max_tokens,
                                         temperature=temperature, patience=patience, names=[name], simple=simple))
