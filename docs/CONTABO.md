# Studoo sur le serveur Contabo, avec des IA 100 % gratuites

Aucun service payant : quand un quota gratuit est épuisé, la demande attend ou l'élève reçoit un message clair.

```
Caddy (HTTPS) ─► web (site) et api (FastAPI) ─► LiteLLM ─► Groq → Cloudflare → OpenRouter
                              │     └── secours transcription ─► worker:8010 (Whisper)
                              └─► Postgres ◄── worker (file toutes les 5 s) ─► LiteLLM, voix locales, Drive de l'élève
```

| Usage | Chemin normal | Quota épuisé ou panne |
|---|---|---|
| Rangement, fiches | `studoo-texte` | message avec le délai avant de réessayer |
| Podcasts, vidéos, exercices, corrections | `studoo-texte`, par sections | la tâche attend 5 min à 1 h (12 reports au plus), puis reprend à la section manquante |
| PDF scannés | `studoo-vision` | message clair |
| Photos de cours et de copies | `studoo-vision` | Qwen3-VL sur le serveur, signalé à l'élève |
| Transcription | `studoo-transcription` | Whisper « small » sur le serveur |
| Voix | Kokoro (A) et Piper (B), sur le serveur | sans objet |

## 1. Ce que LiteLLM doit fournir

`studoo-texte` et `studoo-vision` existent déjà. **À ajouter** dans la configuration de LiteLLM :

```yaml
model_list:
  - model_name: studoo-transcription
    litellm_params:
      model: groq/whisper-large-v3-turbo
      api_key: os.environ/GROQ_API_KEY
    model_info:
      mode: audio_transcription

litellm_settings:
  drop_params: true                # un secours qui ignore un réglage ne fait pas échouer la demande
  turn_off_message_logging: true   # le texte des cours n'apparaît pas dans les journaux
```

- Sur l'entrée Groq de `studoo-texte`, ajoute `reasoning_effort: low` : moins de jetons perdus en réflexion.
- Dans la console Groq (*Settings → Data Controls*), active **Zero Data Retention**.
- Aucun modèle payant dans les secours (`fallbacks`).
- Modèles : `whisper-large-v3-turbo` est le plus rapide ; `whisper-large-v3` est plus précis, avec les mêmes quotas gratuits.
- Tant que `studoo-transcription` n'existe pas, la transcription passe au Whisper local si `STUDOO_WHISPER_URL` est réglé.

Studoo appelle `POST /v1/audio/transcriptions` avec `language=fr` et `response_format=verbose_json`. Formats acceptés
par Groq : webm, ogg, mp4, m4a, mp3, wav, flac. Un son `aac` brut va directement au Whisper local.

## 2. Variables (noms seulement ; les valeurs restent dans les fichiers `.env` du serveur)

| Variable | API | Worker | Valeur attendue |
|---|:-:|:-:|---|
| `LITELLM_BASE_URL` | ✔ | ✔ | `http://litellm:4000/v1` (défaut) |
| `LITELLM_API_KEY` | ✔ | ✔ | une clé LiteLLM ; de préférence une clé virtuelle limitée aux trois modèles plutôt que la clé maître |
| `STUDOO_TEXT_MODEL`, `STUDOO_VISION_MODEL` | ✔ | ✔ | `studoo-texte`, `studoo-vision` (défaut) |
| `STUDOO_TRANSCRIPTION_MODEL` | ✔ | | `studoo-transcription` (défaut) |
| `STUDOO_WHISPER_URL` | ✔ | | `http://studoo-worker:8010` (nom du conteneur) ; vide = pas de secours |
| `JOB_SECRET` | ✔ | ✔ | **la même valeur** des deux côtés, 32 caractères au moins |
| `DATABASE_URL` | ✔ | ✔ | Postgres |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | ✔ | ✔ | client OAuth Google |
| `APP_URL` | ✔ | ✔ | adresse publique du site |
| `SESSION_SECRET`, `ADMIN_EMAILS`, `VAPID_PUBLIC_KEY` | ✔ | | |
| `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT` | | ✔ | |
| `WHISPER_PORT`, `WHISPER_MODEL`, `MODELS_DIR`, `THREADS` | | ✔ | `8010`, `small`, `/models`, `6` |
| `QUOTA_*`, `SENTRY_DSN` | ✔ | `SENTRY_DSN` | facultatifs ; sans DSN, rien ne part chez Sentry |

**À retirer** : `AZURE_OPENAI_KEY`, `AZURE_OPENAI_URL`, `AZURE_OPENAI_MODEL`, `SPEECH_KEY`, `SPEECH_REGION`, `WORKER_QUEUE_URL`,
et `GROQ_API_KEY` sur le worker (elle reste dans LiteLLM). L'application les ignore si elles sont encore là.

## 3. Conteneur du worker

Exemple **non testé** (Docker n'est pas installé sur le PC de développement), à adapter au Compose existant :

```yaml
services:
  studoo-worker:
    build: { context: ., dockerfile: worker/Dockerfile }
    env_file: .env.worker
    networks: [bastos]
    volumes: [studoo-models:/models]
    restart: unless-stopped
    mem_limit: 8g
volumes:
  studoo-models:
networks:
  bastos: { external: true }
```

- **Ne publie jamais le port 8010** (pas de `ports:`) : seul le conteneur de l'API doit le joindre. Il exige aussi un mot de
  passe dérivé de `JOB_SECRET`.
- Le conteneur ne tourne plus en root (utilisateur 10001). Un ancien volume créé par root doit lui être donné :
  `chown -R 10001:10001` sur son contenu.
- Place : environ 1 Go de modèles pour les voix et Whisper, 5 Go de plus si le lecteur de photos local sert un jour.
- Mémoire : le lecteur de photos local utilise environ 5 Go. Le reste tient dans 2 Go (estimation).

## 4. Site et API

- **En-têtes de sécurité** : aujourd'hui, HSTS, CSP, `X-Frame-Options`, `Permissions-Policy` et le cache viennent de
  `vercel.json`, que Caddy ne lit pas. Il faut les **recopier dans Caddy** avant toute ouverture publique, avec les mêmes
  réécritures vers `/` (`/cours`, `/fichier`, `/creer`…).
- **Délais** : une fiche en plusieurs sections ou une transcription locale peut durer plusieurs minutes. Tout proxy placé
  devant l'API doit attendre **300 s** (nginx coupe à 60 s par défaut).
- **Adresse IP de l'élève** : Caddy doit envoyer son propre `X-Forwarded-For`, sans garder celui du navigateur (son
  réglage par défaut). Les limites par adresse et les bannissements en dépendent.

## 5. Ordre de démarrage et contrôles

1. Postgres, puis LiteLLM.
2. API, puis `curl -fsS http://127.0.0.1:18000/api/health`.
3. Worker : `docker compose ps` doit afficher `healthy`. Son contrôle interroge `http://127.0.0.1:8010/health`, qui passe au
   rouge si la boucle est bloquée plus de 15 min.
4. Site, puis Caddy.

L'API et le worker démarrent même si LiteLLM est arrêté : les demandes reçoivent alors un message clair, et les tâches
attendent.

Essai complet, avec un texte inoffensif : une fiche (1 demande), un enregistrement de 20 s (1 demande), un podcast de
10 min (3 à 6 demandes). Vérifie ensuite que les journaux ne contiennent ni clé ni texte de cours.

## 6. Voix : ce qui a été mesuré

Mesures du 23/12/2026 sur le PC de développement (Windows, 6 fils de calcul), **pas sur Contabo**. « Erreurs » = part des mots mal
reconnus par Whisper « small » quand il réécoute la voix, sur les mêmes phrases de cours.

| Voix | Erreurs | Vitesse, PC chargé | Retenue |
|---|---|---|---|
| Kokoro `ff_siwis` (femme) | **0 %** | 0,8 × temps réel | ✔ voix A et vidéos |
| Piper `upmc`, Pierre (homme) | 1,0 % | 2,8 × | ✔ voix B |
| Piper `upmc`, Jessica (femme) | 1,0 % | 2,6 × | |
| Piper `tom` (homme) | 1,0 % | 2,6 × | écartée : même résultat, licence AGPL |
| Piper `siwis` (femme) | 2,4 % | 4,6 × | |
| Kokoro `im_nicola` (homme italien) | 2,1 % | 0,8 × | écartée : accent |
| Piper `gilles` (homme) | 3,5 % | 6,6 × | écartée : 16 kHz, nasales mal lues |
| Kokoro `am_michael` (homme américain) | 8,9 % | 0,8 × | écartée : accent |

Le naturel n'a pas pu être jugé à l'oreille par l'outil qui a fait ces mesures : **écoute un podcast avant l'ouverture**.
Hauteurs des deux voix retenues : 218 Hz et 137 Hz, donc bien distinctes.

Avec le vrai moteur, sur le même PC moins chargé :

| Étape | Mesure |
|---|---|
| Voix A | 2,2 × temps réel |
| Voix B | 14 × temps réel |
| Dialogue complet (pauses, volume, MP3) | 34 s de son en 10,6 s, soit **≈ 3 min pour un podcast de 10 min** |
| Débit de parole, pauses comprises | 130 mots par minute |
| Whisper « small » | 150 s de son en 48 s, soit ≈ 1 min 40 par tranche de 5 min |

**Durées totales estimées** (écriture par les IA gratuites comprise, non mesurées sur Contabo) : podcast de 10 min ≈ 5 à 14 min,
vidéo courte ≈ 1 min 30 à 4 min 30. Avec Azure, c'était ≈ 1 min 50 et 1 min 15. L'élève peut fermer la page : la file, la
progression et le temps restant s'affichent dans « Mes générations », et l'estimation s'ajuste aux vraies durées dès la
troisième génération du même type.

## 7. Limites à connaître

- **Quotas** : Groq accepte environ 100 demandes d'écriture par jour. La limite du site (150 générations par jour) peut donc
  dépasser ce que les offres gratuites servent : la file absorbe, puis une tâche échoue avec un message après 12 reports.
- **Transcription** : Groq donne 30 min de son par heure et 2 h par jour, **pour tout le site**. Un seul cours de 2 h l'épuise ;
  la suite passe au Whisper local, une tranche à la fois.
- Whisper ne dit pas qui parle : Studoo n'affiche plus « Professeur » ni « Élève ».
- L'ancien modèle d'écriture local (Qwen3-4B) est retiré : tout le texte passe par LiteLLM.

## 8. À compléter avant l'ouverture

- `[À COMPLÉTER: vraies durées sur Contabo d'un podcast de 10 min, d'une vidéo courte et d'une tranche transcrite en local]`
- `[À COMPLÉTER: version exacte de LiteLLM installée]`
- `[À COMPLÉTER: limites exactes du compte Groq (console → Limits)]`
- `[À COMPLÉTER: accord de sous-traitance (DPA) et garanties de transfert hors UE de Groq, Cloudflare et OpenRouter, à lire et accepter par l'éditeur]`
- `[À COMPLÉTER: contrat de sous-traitance Contabo et région exacte du serveur]`
