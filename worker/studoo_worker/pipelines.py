"""Les traitements eux-mêmes : podcast, vidéo, fiche, lecture de copie (OCR).

Tout texte long est écrit par SECTIONS courtes (studoo.services.sections : quota gratuit par minute), et chaque section
finie est gardée (queue.step) : une saturation ou une panne ne fait jamais tout recommencer.
"""
import json
import re

from studoo.services import sections
from studoo.services.schemas import Fiche, PodcastScript, VideoScript

from . import drive, exercises, media, queue, settings, voices, writer
from .ocr import NOTICE_LOCAL, read_pages

WORDS_PER_MINUTE = settings.VOICE_WORDS_PER_MINUTE
VOICE_WORK = 1.1         # secondes de calcul par seconde de voix : 0,75 (lecture) + 0,34 (contrôle), voir docs/CONTABO.md
PODCAST_WORDS = 500      # par section : ≈ 3 min 20 à l'oral, ≈ 1 500 jetons de réponse
SLIDES_PER_SECTION = 6
FICHE_SECTIONS = 12


class Cancelled(Exception):
    pass


def _safe(name: str, max_len: int = 80) -> str:
    return re.sub(r"[\\/:*?\"<>|\n\r]+", " ", name).strip()[:max_len] or "Sans titre"


def _podcast_schema(min_lines: int) -> dict:
    """Schéma du script avec un nombre minimal de répliques : les modèles écrivent sinon trop court."""
    schema = PodcastScript.model_json_schema()
    schema["properties"]["lines"]["minItems"] = min_lines
    return schema


def _video_schema(n: int, min_chars: int) -> dict:
    """Schéma avec exactement n diapos et une narration d'au moins min_chars caractères."""
    schema = VideoScript.model_json_schema()
    schema["properties"]["slides"].update(minItems=n, maxItems=n)
    schema["$defs"]["Slide"]["properties"]["narration"]["minLength"] = min_chars
    return schema


def _slices(payload: dict, n: int) -> list[str]:
    texts, cut = sections.slices(payload["sources"], n)
    if cut:
        payload["notice"] = sections.CUT_NOTICE
    return ["DOCUMENTS DE COURS (seule source autorisée) :\n\n" + t + "\n\n" for t in texts]


def _where(part: int, parts: int, same: bool) -> str:
    """Rappelle à l'IA quelle partie des cours traiter (chaque demande est indépendante)."""
    if parts == 1:
        return ""
    if same:  # cours court : chaque section reçoit tout le cours
        return f"Partie {part + 1} sur {parts} : traite seulement la {part + 1}e part (sur {parts}) des notions, dans l'ordre du cours.\n"
    return f"Partie {part + 1} sur {parts} : l'extrait ci-dessus est cette partie du cours, traite-le entièrement.\n"


def _words(lines: list[dict]) -> int:
    return sum(len(line["text"].split()) for line in lines)


def _voice_progress(report, words: int, end: float):
    """Les voix prennent l'essentiel du temps : la barre leur garde l'essentiel de sa place, et annonce ce qui reste."""
    total, best = words / WORDS_PER_MINUTE * VOICE_WORK, 0.0

    def progress(done: float) -> None:
        nonlocal best
        best = done = max(best, done)  # les voix de secours repartent de zéro : la barre, elle, ne recule pas
        left = max(1, round(total * (1 - done)))
        report(25 + (end - 25) * done, f"Enregistrement et contrôle des voix (encore ≈ {left} min)")
    progress(0)
    return progress


def podcast(payload: dict, report) -> tuple:
    minutes = int(payload["options"].get("minutes", 10))
    key, name = payload.get("gemini_key", ""), payload.get("name", "")
    target = minutes * WORDS_PER_MINUTE
    parts = max(1, round(target / PODCAST_WORDS))
    texts = _slices(payload, parts)
    title, lines = "", []

    def section(part: int, brief: str, words: int) -> dict:
        tail = "\n".join(f"{line['speaker']}: {line['text']}" for line in lines[-4:])
        suite = (f"Ceci est la SUITE du podcast. Dernières répliques :\n{tail}\n"
                 "Continue sans refaire d'introduction ni de salutations.\n") if lines else ""
        # Les cours d'abord, puis la consigne.
        return queue.step(payload, f"script{part}", lambda: writer.write(
            texts[part % parts] + "Écris le script d'un podcast éducatif à deux voix (A et B) qui explique ces cours.\n"
            f"Longueur de cette partie : environ {words} mots, au moins {max(4, words // 50)} répliques.\n{suite}{brief}"
            "A et B sont deux élèves passionnés et complices : ils se relancent, posent des questions, donnent des "
            "exemples du cours, reformulent les notions difficiles, avec un ton naturel et vivant "
            "(« Attends, tu veux dire que… ? », « Exactement ! »). Répliques de 1 à 4 phrases, faciles à dire à voix haute : "
            "écris les nombres, symboles et formules en toutes lettres comme on les prononce.",
            _podcast_schema(max(4, words // 50)), gemini_key=key, max_tokens=2500, temperature=0.7, name=name))

    for part in range(parts):
        report(5 + 20 * part / parts, f"Écriture du script par l'IA ({part + 1}/{parts})")
        script = section(part, _where(part, parts, texts[0] == texts[-1])
                         + ("Termine par un récapitulatif des points clés et une phrase de fin.\n" if part == parts - 1
                            else "Ne conclus pas encore : la suite arrive.\n"), PODCAST_WORDS)
        title = title or re.sub(r"\s*[–—:-]\s*(la )?(dernière|première) partie\s*$", "", script["title"], flags=re.I)
        lines += script["lines"]
    for bonus in range(parts):  # trop court : des exercices corrigés en plus (au plus une section par section prévue)
        missing = target - _words(lines)
        if missing < 0.15 * target:
            break
        report(25, "Écriture d'un bonus d'exercices")
        lines += section(parts + bonus, "Écris un BONUS : des exercices d'application corrigés pas à pas, différents des "
                         "précédents, puis une phrase de fin.\n", min(PODCAST_WORDS, max(150, missing)))["lines"]
    audio, notice = voices.synthesize([(line["speaker"], line["text"]) for line in lines], gemini_key=key,
                                      job_id=payload.get("job_id", ""), progress=_voice_progress(report, _words(lines), 94))
    report(95, "Finitions")
    props = {"minutes": str(round(media.seconds(audio) / 60))}
    if notice:
        props["voiceNote"] = notice
    return audio, f"Podcast — {_safe(title)}.mp3", "audio/mpeg", "podcast", props


def video(payload: dict, report) -> tuple:
    """Vidéo « animée dans le navigateur » : script des diapos (JSON) + voix (MP3) avec le moment de chaque diapo.

    Le navigateur anime les diapos en suivant la voix (et peut en faire un MP4) : rien à monter sur le serveur.
    """
    fmt = payload["options"].get("format", "short")
    minutes, slides_n = {"short": (2, 6), "medium": (10, 20), "long": (30, 48)}[fmt]
    key = payload.get("gemini_key", "")
    words_per_slide = minutes * WORDS_PER_MINUTE // slides_n
    parts = -(-slides_n // SLIDES_PER_SECTION)
    texts = _slices(payload, parts)
    title, slides = "", []
    for part in range(parts):
        n = min(SLIDES_PER_SECTION + 2, -(-(slides_n - len(slides)) // (parts - part)))  # rattrape une section trop courte
        report(5 + 20 * part / parts, f"Écriture des diapos ({len(slides) + 1}-{len(slides) + n} sur {slides_n})")
        done = "; ".join(s["title"] for s in slides)
        context = f"\nDiapos déjà écrites : {done}. Écris les {n} SUIVANTES, sans répéter.\n" if slides else "\n"
        context += _where(part, parts, texts[0] == texts[-1])
        if part == parts - 1:
            context += "La dernière diapo est un récapitulatif.\n"
        script = queue.step(payload, f"diapos{part}", lambda: writer.write(
            texts[part] + "Prépare une vidéo explicative sous forme de diaporama dessiné à la main, commentée par une voix chaleureuse.\n"
            f"Écris EXACTEMENT {n} diapos. Narration d'environ {words_per_slide} mots par diapo : phrases complètes, "
            "ton vivant de prof sympa, avec un exemple du cours ; écris les nombres et formules comme on les prononce. "
            f"Puces très courtes (5 mots max), dans l'ordre où la narration les aborde.{context}",
            _video_schema(n, words_per_slide * 4), gemini_key=key, max_tokens=400 + n * (words_per_slide * 3 + 150),
            temperature=0.6, name=payload.get("name", "")))
        title = title or script["title"]
        slides += script["slides"][:n]
    if not slides:
        raise writer.WriterError("L'IA n'a pas écrit de diapo : réessaie.")
    words = sum(len(s["narration"].split()) for s in slides)
    clips = voices.synthesize_groups([[(settings.VIDEO_VOICE, s["narration"])] for s in slides], gemini_key=key,  # une seule voix
                                     job_id=payload.get("job_id", ""), progress=_voice_progress(report, words, 85))
    report(85, "Calage des diapos sur la voix")
    gap = media.silence_mp3(0.7)
    chunks, t = [], 0.0
    for slide, clip in zip(slides, clips):
        slide["start"], slide["end"] = round(t, 2), round(t + media.seconds(clip), 2)
        chunks += [clip, gap]
        t = slide["end"] + media.seconds(gap)
    audio = media.join_mp3(chunks)
    doc = {"version": 1, "title": title, "format": fmt, "voice": "studoo", "duration": round(t, 2), "slides": slides}
    if clips.notice:
        doc["voiceNote"] = clips.notice
    data = json.dumps(doc, ensure_ascii=False).encode()
    props = {"format": fmt, "minutes": str(max(1, round(t / 60)))}
    if clips.notice:
        props["voiceNote"] = clips.notice
    return data, f"Vidéo — {_safe(title)}.json", "application/json", "video-anim", props, audio


def fiche(payload: dict, report) -> tuple:
    texts = _slices(payload, sections.needed(payload["sources"], FICHE_SECTIONS))
    parts = []
    for i, text in enumerate(texts):
        report(10 + 80 * i / len(texts), "Écriture de la fiche par l'IA")
        parts.append(queue.step(payload, f"fiche{i}", lambda: writer.write(
            sections.fiche_prompt(text, payload.get("course", ""), payload.get("chapter", ""), i, len(texts)),
            Fiche.model_json_schema(), gemini_key=payload.get("gemini_key", ""), temperature=0.4,
            name=payload.get("name", ""))))
    result = sections.merge_fiches(parts)
    data = json.dumps(result, ensure_ascii=False, indent=2).encode()
    return data, f"Fiche — {_safe(result['title'], 70)}.json", "application/json", "fiche", {}


def ocr(payload: dict, report) -> tuple[bytes, str, str, str, dict]:
    texts, local = read_pages(payload, report, 5, 85)
    if local:
        payload["notice"] = NOTICE_LOCAL
    title = _safe(payload["options"].get("title") or "Texte lu", 70)
    body = f"# {title}\n\n" + "\n\n---\n\n".join(texts)
    return body.encode(), f"{title} (texte).md", "text/markdown", "scan-text", {}


PIPELINES = {"podcast": podcast, "video": video, "fiche": fiche, "ocr": ocr,
             "exercices": exercises.sheet, "correction": exercises.correct}


def run(job: dict, payload: dict, report) -> tuple[str, str, str]:
    """Exécute la tâche puis range le résultat dans le Drive ; renvoie (id du fichier, nom, message pour l'élève)."""
    data, name, mime, kind, props, *extra = PIPELINES[job["kind"]](payload, report)
    report(97, "Rangement dans ton Google Drive")
    token = drive.access_token(payload["refresh_token"])
    props = {**props, "jobId": job["id"]}  # chaque fichier porte l'identifiant de SA tâche : envoi idempotent

    def upload_once(**kw) -> dict:
        # Tâche relancée après un envoi réussi (coupure, verrou expiré…) : on reprend le fichier déjà rangé.
        found = drive.find_job_file(token, job["id"], kw["kind"])
        return found or drive.upload(token, folder_id=payload["folder_id"], **kw)

    if extra and extra[0]:  # vidéo : la voix est un fichier à part (caché), relié au script des diapos
        audio = upload_once(name=name.rsplit(".", 1)[0] + " (voix).mp3", mime="audio/mpeg", data=extra[0],
                            kind="video-audio", props={"jobId": job["id"]})
        props = {**props, "audioId": audio["id"]}
    saved = upload_once(name=name, mime=mime, data=data, kind=kind, props=props)
    pdf_id = payload["options"].get("pdf_id")
    if job["kind"] == "ocr" and pdf_id:
        drive.set_props(token, pdf_id, {"textId": saved["id"]})  # relie le texte lu au PDF numérisé
    return saved["id"], saved.get("name", name), " ".join(filter(None, [payload.get("notice"), props.get("voiceNote")]))
