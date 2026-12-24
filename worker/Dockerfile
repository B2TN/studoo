# Serveur de tâches Studoo (podcasts, vidéos, exercices, corrections, voix, Whisper de secours) : tout sur processeur.
# Construit depuis la racine du dépôt :  docker build -f worker/Dockerfile .
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libgomp1 ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home studoo && install -d -o studoo -g studoo /models

WORKDIR /app
# PyTorch « CPU » (beaucoup plus léger que la version GPU) pour la lecture des copies (Qwen3-VL)
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir "transformers>=5,<6" accelerate
COPY worker/requirements.txt worker/requirements.txt
RUN pip install --no-cache-dir -r worker/requirements.txt
# Voix principales (Pocket TTS) : environnement à part, qui réutilise PyTorch mais garde ses propres versions de tokenizers
# et huggingface-hub, incompatibles avec celles de transformers.
COPY worker/requirements-pocket.txt worker/requirements-pocket.txt
RUN python -m venv --system-site-packages /opt/pocket \
    && /opt/pocket/bin/pip install --no-cache-dir -r worker/requirements-pocket.txt

# Code : le worker réutilise la base de données et les schémas de l'API
COPY backend/studoo backend/studoo
COPY worker/studoo_worker worker/studoo_worker
ENV PYTHONPATH="/app/backend:/app/worker" PYTHONUNBUFFERED=1 MODELS_DIR=/models HF_HOME=/models/hf

# Ni jeton Hugging Face ni état de voix ici : les états se posent sur le volume (docs/CONTABO.md, « Voix »).
# Modèles (≈ 1,7 Go de voix et Whisper, ≈ 5 Go avec le lecteur de photos de secours) : téléchargés au premier besoin dans
# /models. Un volume monté là évite de les reprendre à chaque redémarrage.
USER studoo
VOLUME /models
EXPOSE 8010
# Vert tant que la boucle principale donne signe de vie (WHISPER_PORT=0 coupe ce service : retirer alors ce contrôle).
HEALTHCHECK --interval=60s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/health', timeout=4)"]
CMD ["python", "-m", "studoo_worker", "loop"]
