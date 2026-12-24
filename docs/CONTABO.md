# Studoo sur le serveur Contabo, avec des IA 100 % gratuites

> Installation en production depuis le 24/12/2026 : <https://studoo.bastos.work>.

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
| Voix | Pocket TTS, sur le serveur, phrase par phrase avec contrôle | Kokoro (A) et Piper (B) pour tout le fichier, signalé à l'élève |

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
| `POCKET_VOICE_A`, `POCKET_VOICE_B` | | ✔ | chemins des états de voix (section 6) |
| `POCKET_ENABLED`, `POCKET_THREADS`, `POCKET_TIMEOUT` | | ✔ | `1`, `4`, `120` (secondes pour une phrase) |
| `POCKET_MODEL`, `POCKET_PYTHON`, `HF_HOME` | | ✔ | `french_24l`, `/opt/pocket/bin/python`, `/models/hf` (réglés par l'image) |
| `VIDEO_VOICE`, `VOICE_WORDS_PER_MINUTE` | | ✔ | `A` (narratrice) ou `B` ; `170` (section 6) |
| `HF_TOKEN` | | | **jamais dans `.env.worker`** : une seule commande, au premier téléchargement (section 6) |
| `QUOTA_*`, `SENTRY_DSN` | ✔ | `SENTRY_DSN` | facultatifs ; sans DSN, rien ne part chez Sentry |

**Anciennes variables, plus lues par le code** (à retirer si elles restent) : `AZURE_OPENAI_KEY`, `AZURE_OPENAI_URL`, `AZURE_OPENAI_MODEL`, `SPEECH_KEY`, `SPEECH_REGION`, `WORKER_QUEUE_URL`,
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
- Place : environ 1,7 Go de modèles pour les voix et Whisper, 5 Go de plus si le lecteur de photos local sert un jour.
- Mémoire : Pocket utilise 2,7 à 2,9 Go (mesure de Muse), le lecteur de photos local environ 5 Go. Les deux ne sont jamais
  chargés ensemble : Pocket s'arrête avant, et le lecteur quitte la mémoire dès les photos lues. Une seule tâche tourne à la fois.
- Si la limite `mem_limit` est atteinte, Linux arrête Pocket en premier : le worker continue avec les voix de secours.

## 4. Site et API

- **En-têtes de sécurité** : HSTS, CSP, `X-Frame-Options`, `Permissions-Policy`, le cache et les réécritures vers `/` (`/cours`,
  `/fichier`, `/creer`…) sont réglés dans Caddy. Le dépôt ne contient aucun Caddyfile : la configuration vit sur le serveur.
  `vercel.json` date de l'ancien hébergement (avant le 24/12/2026) : il n'est plus appliqué, il sert seulement de liste de référence.
- **Pages** : `/` et ces réécritures servent `index.html`. `404.html` ne sert qu'aux adresses inconnues, avec le code 404. Contrôle :
  `curl -s -o /dev/null -w "%{http_code}" <adresse>/` doit répondre 200, et `<adresse>/nexiste-pas` 404.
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

## 6. Voix

### Installer les voix principales (Pocket TTS)

1. **États de voix.** Pose les deux fichiers `.safetensors` sur le volume, jamais dans Git ni dans l'image :

   | Voix à l'écran | Fichier (chemin dans le conteneur) | Variable |
   |---|---|---|
   | Narratrice (A) | `/models/pocket/voice-nadine.safetensors` | `POCKET_VOICE_A` |
   | Narrateur (B) | `/models/pocket/voice-remi.safetensors` | `POCKET_VOICE_B` |

   Ils doivent appartenir à l'utilisateur du conteneur, sinon `600` empêche le worker de les lire :
   `chown 10001:10001` puis `chmod 600` sur les deux fichiers.
2. **Modèle.** Avec `HF_TOKEN` présent dans le terminal du serveur (sans l'afficher), une seule fois :

   ```bash
   docker compose run --rm -e HF_TOKEN studoo-worker /opt/pocket/bin/python -I worker/studoo_worker/pocket_server.py download french_24l
   ```

   Garde bien `-I` : sans lui, Python prend `studoo_worker/queue.py` pour son propre module `queue`, et la commande échoue sur
   `No module named 'sqlalchemy'`. Le worker lance déjà Pocket avec `-I`.

   La réponse attendue est « Modèle Pocket complet présent dans le cache. » On peut aussi copier un cache existant dans
   `/models/hf/hub`, avec le même propriétaire. Le cache doit venir de **pocket-tts 4.0.1** : une autre version peut demander
   une autre révision du modèle, et les états de voix doivent avoir été créés avec la même.
3. **Contrôle.** Lance un podcast de test. Les journaux affichent « Pocket TTS prêt ». S'ils affichent « voix de secours », la
   raison est entre parenthèses.

Ensuite, Pocket fonctionne **sans réseau et sans jeton** (`HF_HUB_OFFLINE=1` est imposé à son processus, qui ne reçoit aucun
secret du worker).

### Comment une voix est fabriquée

- Pocket tourne dans un processus à part, chargé une fois. Il a son propre environnement Python (`/opt/pocket`) : il demande
  `tokenizers` < 0.22, et le lecteur de photos de secours ≥ 0.23.
- Chaque **phrase** est générée seule : en réplique entière, Pocket avale parfois une phrase.
- Whisper réécoute les phrases par paquets de 25 s. La comparaison se fait sur la prononciation (« 1789 » = « mille sept cent
  quatre-vingt-neuf »). Une phrase notée sous 0,75 est refaite, 3 lectures au plus, et la meilleure est gardée. Les journaux
  donnent le nombre de relectures et les notes, jamais le texte.
- Volume réglé par un gain constant pour chaque voix, sans `loudnorm`.
- Les phrases contrôlées sont gardées, chiffrées, dans `/models/voice-cache/<tâche>` : une tâche coupée reprend où elle en était.
  Le dossier est effacé à la fin de la tâche, ou au bout de 24 h après un échec.
- Si Pocket s'arrête, il est relancé une fois. S'il échoue encore, **tout** le fichier est lu par Kokoro et Piper, et l'élève
  voit « Voix habituelles indisponibles ».

### Mesures

| Mesure | Où | Résultat |
|---|---|---|
| Lecture Nadine et Rémi | **Contabo, par Muse** (23/12/2026) | 51-54 s de son en 38-42 s, soit 0,75 s de calcul par seconde |
| Mémoire, chargement | **Contabo, par Muse** | pic 2,7-2,9 Go ; ≈ 1,5 s depuis le cache |
| Podcast complet, contrôle des voix compris | **Contabo, par Muse** (24/12/2026) | 75,9 s de son en 70,8 s, soit 0,93 s de calcul par seconde |
| Notes du contrôle, Nadine et Rémi | **Contabo, par Muse** | 0,835 à 1, aucune relecture, voix de secours non utilisées |
| Podcast de 10 min, voix et contrôle, sans l'écriture du script | **Contabo, déduit** | ≈ 9,3 min |
| Débit | **Contabo, par Muse** | duo 186 mots/min ; Nadine ≈ 166 ; Rémi ≈ 178 |
| Lecture, voix de test du catalogue | PC de développement | 1,4 s de calcul par seconde (plus lent que Contabo) |
| Contrôle par Whisper « small » | PC de développement | 0,34 s de calcul par seconde |
| Notes du contrôle | PC de développement, 10 phrases | correctes : 0,86 à 1 ; coupée en deux : 0,52 ; avalée : 0 |
| Fils de calcul | PC de développement | 1 : 1,72 ; 2 : 1,51 ; 4 : 1,41 ; 6 : 1,46 |
| Transcription de secours d'un cours, Whisper « small » | PC de développement | ≈ 1 min 40 par tranche de 5 min |

**Durées totales estimées** (voix et contrôle mesurés par Muse + écriture par les IA gratuites) : podcast de 10 min ≈ 10 à
17 min, vidéo courte ≈ 2 à 5 min. L'élève peut fermer la page. L'estimation s'ajuste aux vraies durées dès la troisième
génération du même type.

**Débit :** la longueur des scripts suppose `VOICE_WORDS_PER_MINUTE=170`, valeur mesurée avec Nadine et Rémi. Avec d'autres voix,
divise le nombre de mots d'un podcast par sa durée et change la variable.

**Longueur :** une vidéo de 2 min vise 328 mots, silences entre diapos déduits. Un script sous 80 % ou au-dessus de 130 % est
redemandé une fois à l'IA. Ensuite, des phrases entières sont retirées tant qu'il dépasse 105 % de la cible, ou 140 % de la part
d'une diapo. Un podcast rattrape l'écart à chaque section ; au-dessus de 115 %, il est ramené à 110 %.

**Réponse de l'IA hors format :** le JSON est réparé si c'est sans risque, sinon redemandé avec une consigne plus simple, 3 demandes au
plus. Les journaux donnent la raison (« réponse coupée », « champ slides[2].title ») sans le texte. Beaucoup de lignes « hors
format » : vérifie quel modèle de la cascade LiteLLM répond.

### Dépannage

| Symptôme | À vérifier |
|---|---|
| « état de voix absent ou illisible » | chemin, propriétaire `10001`, droits `600` |
| « modèle non chargé (LocalEntryNotFoundError) » | cache absent de `/models/hf`, ou d'une autre version : relance l'étape 2 |
| « processus arrêté ou bloqué » | mémoire (`docker stats`), puis `POCKET_TIMEOUT` |
| « Contrôle des voix impossible » | modèle Whisper absent : le son est livré sans contrôle |
| Grain, souffle, voix métallique | l'enregistrement de référence : un **WAV propre**, jamais un MP3 basse qualité ; recrée l'état de voix |
| Souffle qui monte dans les silences | ne pas ajouter de `loudnorm` : il remonte les passages faibles |
| Beaucoup de relectures | voix de référence trop bruitée, ou texte plein de symboles |

### Voix : droits et mentions

- Pocket TTS par Kyutai, poids CC BY 4.0. Enregistrements sources LibriVox, domaine public. Mentions affichées dans `/cgu#voix`.
- À l'écran, les voix s'appellent « narratrice » et « narrateur ». Les noms des lecteurs d'origine n'apparaissent jamais.
- **À trancher.** Les [conditions d'accès au modèle](https://huggingface.co/kyutai/pocket-tts) interdisent le
  clonage de voix sans consentement explicite et légal. Le domaine public autorise l'usage des enregistrements, mais les lecteurs
  n'ont pas donné ce consentement précis.

### Voix de secours (Kokoro et Piper) : mesures d'origine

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


## 7. Limites à connaître

- **Quotas** : Groq accepte environ 100 demandes d'écriture par jour. La limite du site (150 générations par jour) peut donc
  dépasser ce que les offres gratuites servent : la file absorbe, puis une tâche échoue avec un message après 12 reports.
- **Transcription** : Groq donne 30 min de son par heure et 2 h par jour, **pour tout le site**. Un seul cours de 2 h l'épuise ;
  la suite passe au Whisper local, une tranche à la fois.
- Whisper ne dit pas qui parle : Studoo n'affiche plus « Professeur » ni « Élève ».
- L'ancien modèle d'écriture local (Qwen3-4B) est retiré : tout le texte passe par LiteLLM.

## 8. À compléter

- `[À COMPLÉTER: vraies durées sur Contabo d'un podcast de 10 min entier, d'une vidéo courte avec le script recalé, et d'une tranche transcrite en local]`
- `[À COMPLÉTER: version de pocket-tts utilisée pour créer les états de voix (attendue : 4.0.1)]`
- `[À COMPLÉTER: décision d'Emmanuel sur le consentement au clonage demandé par Kyutai]`
- `[À COMPLÉTER: prénoms des voix, si Emmanuel en choisit à la place de « narratrice » et « narrateur »]`
- `[À COMPLÉTER: version exacte de LiteLLM installée]`
- `[À COMPLÉTER: limites exactes du compte Groq (console → Limits)]`
- `[À COMPLÉTER: accord de sous-traitance (DPA) et garanties de transfert hors UE de Groq, Cloudflare et OpenRouter, à lire et accepter par l'éditeur]`
- `[À COMPLÉTER: contrat de sous-traitance Contabo et région exacte du serveur]`
