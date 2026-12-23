"""Processus Pocket TTS (Kyutai) : le modèle est chargé une fois et reste en mémoire.

Lancé avec un AUTRE Python que le worker (/opt/pocket, voir Dockerfile) : Pocket demande tokenizers < 0.22, le lecteur de
photos de secours demande ≥ 0.23. Ce fichier n'importe donc rien de Studoo.

    pocket_server.py serve MODELE THREADS   une demande JSON par ligne, réponse = une ligne JSON puis le son (float32)
    pocket_server.py download MODELE        premier téléchargement, le seul moment où HF_TOKEN sert
"""
import json
import logging
import os
import sys
from pathlib import Path


def serve(model_name: str, threads: int, asks, out) -> None:
    def reply(head: dict, data: bytes = b"") -> None:
        out.write(json.dumps(head).encode() + b"\n" + data)
        out.flush()

    try:
        import torch
        from pocket_tts import TTSModel
        torch.set_num_threads(threads)  # après l'import : pocket_tts le force à 1
        model = TTSModel.load_model(language=model_name)
    except Exception as exc:  # noqa: BLE001 - le type seul : un message pourrait contenir le texte d'un élève
        return reply({"error": type(exc).__name__})
    reply({"rate": model.sample_rate})
    states = {}
    for line in asks:
        ask = json.loads(line)
        try:
            voice = ask["voice"]
            if voice not in states:
                states[voice] = model.get_state_for_audio_prompt(Path(voice))
            audio = model.generate_audio(states[voice], ask["text"]).numpy().astype("<f4")
        except Exception as exc:  # noqa: BLE001
            reply({"error": type(exc).__name__})
            continue
        reply({"samples": len(audio)}, audio.tobytes())


def download(model_name: str) -> None:
    from pocket_tts import TTSModel
    if TTSModel.load_model(language=model_name).has_voice_cloning:
        print("Modèle Pocket complet présent dans le cache.")
    else:
        sys.exit("Modèle protégé refusé (HF_TOKEN absent, ou accès non accordé) : seule la version sans clonage est là.")


if __name__ == "__main__":
    if sys.argv[1] == "download":
        download(sys.argv[2])
    else:
        logging.disable(logging.CRITICAL)  # pocket_tts écrit des extraits du texte dans ses journaux
        try:  # mémoire pleine : Linux arrête ce processus avant le worker, qui passe alors aux voix de secours
            Path("/proc/self/oom_score_adj").write_text("1000")
        except OSError:
            pass
        answers = os.fdopen(os.dup(1), "wb")
        os.dup2(2, 1)  # un « print » d'une bibliothèque ne doit pas se mêler aux réponses
        serve(sys.argv[2], int(sys.argv[3]), sys.stdin.buffer, answers)
