"""Lecture des copies / feuilles photographiées.

1. IA de vision gratuite, par LiteLLM (ou Gemini si l'élève l'a choisi) ;
2. secours : Qwen3-VL (Apache 2.0) sur le processeur du serveur, plus lent mais sans quota (comparaison : docs/OCR.md).
"""
import base64
import logging
from functools import lru_cache
from io import BytesIO

from studoo.services.litellm import AIError

from . import pocket, queue, settings, writer

log = logging.getLogger(__name__)
PROMPT = ("Recopie fidèlement tout le texte de cette page (manuscrit ou imprimé), dans l'ordre, en Markdown. "
          "Écris les formules mathématiques en LaTeX entre $…$. Si un mot est barré, ignore-le. "
          "Décris un schéma en une ligne entre crochets. N'ajoute rien qui n'est pas écrit.")
SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
NOTICE_LOCAL = "Quota gratuit de lecture des photos atteint : lu par le lecteur de secours du serveur, vérifie le texte."


@lru_cache(maxsize=1)
def _model():
    pocket.stop()  # ≈ 3 Go rendus avant d'en prendre 5 ; les voix se rechargent en quelques secondes au besoin
    import torch
    from transformers import AutoModelForImageTextToText, AutoProcessor
    torch.set_num_threads(settings.THREADS)
    cache = str(settings.MODELS_DIR / "hf")
    processor = AutoProcessor.from_pretrained(settings.OCR_MODEL, cache_dir=cache)
    model = AutoModelForImageTextToText.from_pretrained(settings.OCR_MODEL, dtype=torch.bfloat16,
                                                        device_map="cpu", cache_dir=cache)
    return processor, model


def read_page(image_b64: str) -> str:
    """Lecteur local (secours)."""
    import torch
    from PIL import Image
    processor, model = _model()
    image = Image.open(BytesIO(base64.b64decode(image_b64))).convert("RGB")
    image.thumbnail((1280, 1280))  # assez pour lire, sans exploser le temps de calcul
    messages = [{"role": "user", "content": [{"type": "image", "image": image}, {"type": "text", "text": PROMPT}]}]
    inputs = processor.apply_chat_template(messages, tokenize=True, add_generation_prompt=True,
                                           return_dict=True, return_tensors="pt")
    with torch.inference_mode():
        out = model.generate(**inputs, max_new_tokens=1500, do_sample=False)
    return processor.batch_decode(out[:, inputs["input_ids"].shape[1]:], skip_special_tokens=True)[0].strip()


def read_pages(payload: dict, report, start: float, span: float) -> tuple[list[str], bool]:
    """Texte de chaque photo (une demande par page) ; renvoie aussi « lu en partie par le lecteur local ? »."""
    try:
        return _read_pages(payload, report, start, span)
    finally:
        _model.cache_clear()  # ≈ 5 Go rendus : la tâche suivante peut avoir besoin des voix (≈ 3 Go)


def _read_pages(payload: dict, report, start: float, span: float) -> tuple[list[str], bool]:
    pages, texts, local = payload["images"], [], False
    for i, img in enumerate(pages):
        report(start + span * i / len(pages), f"Lecture de la page {i + 1}/{len(pages)}")

        def read(img=img) -> dict:
            if not local:  # quota épuisé sur une page : inutile de redemander pour les suivantes
                try:
                    return {**writer.write(PROMPT, SCHEMA, images=[img], max_tokens=1800, temperature=0.1, patience=65,
                                           gemini_key=payload.get("gemini_key", "")), "local": False}
                except AIError as exc:
                    log.warning("Vision indisponible (%s) : lecteur local", exc.code)
            return {"text": read_page(img), "local": True}

        page = queue.step(payload, f"page{i}", read)
        texts.append(page["text"])
        local = local or page["local"]
    return texts, local
