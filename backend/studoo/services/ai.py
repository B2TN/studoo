"""Choix du moteur d'IA pour chaque demande « en direct ».

Par défaut : les IA gratuites de Studoo, uniquement par le serveur LiteLLM d'Emmanuel (services/litellm.py).
Aucune donnée ne part chez Google. Seulement si l'élève a enregistré SA clé Gemini ET coché cette fonctionnalité :
Gemini avec sa clé.
"""
import base64
from typing import TypeVar

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError

from ..config import get_settings
from ..limits import consume
from . import fake, gemini, litellm, user_keys

T = TypeVar("T", bound=BaseModel)

GROUNDING_RULE = (
    "Règle absolue : tu utilises UNIQUEMENT les informations présentes dans les documents "
    "de cours fournis. Tu n'ajoutes aucun fait, date, exemple ou chiffre qui n'y figure pas. "
    "Si une information manque, tu ne l'inventes pas. "
    "Tu réponds dans la langue des documents (français par défaut)."
)


def http_error(exc: litellm.AIError) -> HTTPException:
    """Erreur de l'IA → réponse HTTP : message en français et, si utile, délai avant de réessayer."""
    headers = {"Retry-After": str(exc.retry_in)} if exc.retry_in else None
    return HTTPException(exc.status, detail={"code": exc.code, "message": exc.message, "retry_in": exc.retry_in},
                         headers=headers)


async def generate_json(*, feature: str, tier: str, sub: str, schema: type[T], prompt: str, system: str = "",
                        media: list[tuple[bytes, str]] | None = None, fake_key: str = "", temperature: float = 0.4,
                        max_tokens: int = 3000, patience: float = 20, names: list[str] | None = None) -> T:
    """Réponse JSON conforme à `schema`, par le moteur choisi pour `feature` (voir user_keys.FEATURES).

    `tier` vide : suite d'une demande déjà comptée (section suivante d'une fiche, page suivante d'un PDF).
    """
    key = user_keys.key_for(sub, feature)
    if key:  # choix explicite de l'élève : sa clé, son quota Google
        return await gemini.generate_json(key=key, schema=schema, prompt=prompt, system=system, media=media,
                                          temperature=temperature)
    if tier:
        consume(tier, sub)
    if get_settings().ai_fake_enabled:
        return schema.model_validate(fake.answer(fake_key or schema.__name__, prompt))
    try:
        return schema.model_validate(await litellm.chat_json(
            prompt, schema.model_json_schema(), system=system, temperature=temperature, max_tokens=max_tokens,
            images=[base64.b64encode(data).decode() for data, _ in media or []], patience=patience, names=names))
    except litellm.AIError as exc:
        raise http_error(exc) from None
    except ValidationError:
        raise HTTPException(502, detail={"code": "ai_bad_output", "message": "Réponse de l'IA illisible. Réessaie."}) from None
