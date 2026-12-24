# Architecture et faisabilité

> Document de décision rédigé avant le code (23/11/2026), tenu à jour pour l'architecture : depuis le 24/12/2026, tout tourne
> sur le serveur Contabo (<https://studoo.bastos.work>). Les passages plus anciens sont datés. Chaque choix est expliqué
> en une ou deux phrases ; les limites sont dites franchement.

## 1. Vue d'ensemble

```
 Navigateur (HTML/CSS/JS + Vite)
   │  ├── Google Identity Services : bouton « Se connecter avec Google »
   │  ├── Google Drive API (directement, avec le jeton de l'utilisateur)
   │  │     → les cours ne passent JAMAIS par notre serveur pour être stockés
   │  └── fetch("/api/...")  (même domaine, cookie de session httpOnly)
   ▼
 Caddy (HTTPS) ──► site, et API FastAPI (Python), en conteneurs Docker
   ├── /api/auth/*   échange du code OAuth
   ├── /api/ai/*     IA : LiteLLM (clés des fournisseurs cachées)
   ├── robots d'emploi du temps (Pronote, ENT, ADE, Celcat…)
   ├── /api/events   analytics maison (sans cookie)
   └── /api/admin/*  réservé à ADMIN_EMAILS
   ▼
 Base Postgres (sur le serveur) : comptes, compteurs, tâches en cours (chiffrées), signalements, bannissements
   ▼
 Serveur de tâches (conteneur à part) : podcasts, vidéos, exercices, photos ──► Drive de l'élève
```

**Pourquoi ce découpage ?** Le navigateur parle directement à Google Drive avec le jeton
de l'utilisateur : nos serveurs ne stockent aucun cours. Le serveur ne sert qu'à cacher
les clés d'IA, valider les données et compter les visites.

## 2. Connexion Google (seul moyen de connexion)

| Élément | Choix | Pourquoi |
|---|---|---|
| Flux | OAuth 2.0 « authorization code » (popup GIS → backend) | Le secret client reste côté serveur. |
| Scopes | `openid email profile` + `https://www.googleapis.com/auth/drive.file` | `drive.file` = l'appli ne voit **que les fichiers qu'elle a créés**. C'est un scope « non sensible » : pas d'audit de sécurité payant. |
| Session | Cookie `httpOnly`, `Secure`, `SameSite=Lax`, signé ; le *refresh token* Google y est **chiffré** | Pas de table de jetons sur le serveur. Le navigateur demande un jeton Drive frais via `/api/auth/token`. |
| Admin | Variable d'env. `ADMIN_EMAILS` | Pages `/admin` et `/analytics` réservées. |

**Limites :**
- Mode « test » (choisi pour démarrer) : 100 comptes max, ajoutés à la main dans la console Google, et le jeton expire tous les 7 jours (reconnexion).
- Passage en public : vérification de marque Google (gratuite, quelques jours) — il faut une page d'accueil, RGPD et CGU en ligne (prévues).
- `drive.file` ne permet pas de parcourir les fichiers déjà présents dans le Drive : on importe depuis l'appareil (le fichier devient alors « créé par l'appli »).

## 3. IA : LiteLLM et modèles open source (Contabo)

**Par défaut, aucune donnée ne part chez Google, et rien n'est payant.** Studoo ne parle qu'à LiteLLM, sur le serveur.

| Usage | Où ça tourne | Quand le quota gratuit est épuisé |
|---|---|---|
| Transcription (tranches de 5 min) | `studoo-transcription` (Groq Whisper) | Whisper sur le serveur de tâches. Personne n'est identifié dans le texte. |
| Rangement, titres, fiches | `studoo-texte` : Groq → Cloudflare → OpenRouter | Message clair avec le délai avant de réessayer. |
| Lecture des PDF scannés | `studoo-vision` (Groq) | Message clair. |
| Photos de cours et copies | `studoo-vision`, depuis le serveur de tâches | Qwen3-VL sur le serveur (lent, signalé à l'élève). |
| Podcasts, vidéos, exercices, corrections | `studoo-texte`, section par section | La tâche attend (5 min à 1 h) puis reprend à la section manquante. |
| Voix | Pocket TTS, sur le serveur, phrase par phrase avec contrôle | Kokoro et Piper pour tout le fichier, signalé à l'élève. |

**Règles.** Un cours long est découpé en sections pour rester sous la limite par minute de Groq. Un refus (429) est réessayé
en respectant `Retry-After`, 4 fois au plus. Avant l'envoi, les e-mails, numéros de téléphone français et le nom complet
de l'élève sont retirés du texte (`services/litellm.py`).

**Gemini, en option personnelle.** Un élève peut enregistrer **sa** clé dans les réglages (chiffrée, jamais renvoyée au
navigateur ni écrite dans un journal), puis cocher des usages, **tous décochés** au départ. Pour une case cochée,
Gemini passe en premier, puis les outils de Studoo si Gemini échoue.

**Quotas.** `QUOTA_LITE_PER_DAY` / `QUOTA_FLASH_PER_DAY` (partagés), `QUOTA_USER_PER_DAY`, `QUOTA_JOBS_PER_DAY` et
`QUOTA_SITE_JOBS_PER_DAY` protègent les offres gratuites. La clé Gemini d'un élève ne les consomme pas pour les demandes en direct.

## 4. Fonctionnalités : comment, et ce qui est réaliste

### 4.1 Transcription
Micro → `MediaRecorder` (Opus, ~1 Mo / 5 min) → tranche envoyée à `/api/ai/transcribe` →
Whisper → texte renvoyé → **l'audio est effacé de la mémoire** (jamais écrit sur disque, ni Drive,
ni serveur). Texte affiché au fil du cours (~1 min de décalage). Durée max : 2 h.
Consentement : engagement accepté une fois, puis rappel discret.
Ensuite : page de confirmation (cours/chapitre estimés, titre auto).

### 4.2 Numérisation de cours papier
Traitement d'image **écrit à la main en JavaScript** (`frontend/src/lib/scan-core.js`, ~200 lignes,
au lieu d'OpenCV.js qui pèse ~10 Mo) : détection de la feuille (seuil d'Otsu + plus grande zone claire),
coins ajustables à la main, redressement par homographie, suppression des ombres (normalisation de
l'éclairage) et contraste. PDF assemblé avec **pdf-lib**. La photo ne quitte jamais l'appareil
(seule une copie réduite est envoyée à l'IA de vision, ou lue par Qwen3-VL sur le serveur si elle est saturée).

### 4.3 Fiches
L'IA d'écriture produit un JSON structuré (titres, définitions, encadrés, schémas simples), rendu par le
site dans le style cahier. Fichier `.fiche.json` sur Drive + bouton « Exporter en PDF »
(impression navigateur avec feuille de style dédiée).

### 4.4 Podcasts (10 / 20 / 30 min)
Le serveur de tâches fait écrire un dialogue à deux voix par section, **uniquement à partir des
cours sélectionnés**, puis le fait lire par des voix locales (Pocket TTS) et range le MP3 dans le Drive.
Détails : [CONTABO.md](CONTABO.md).

### 4.5 Vidéos explicatives (≈2 / 10 / 30 min)
Pas de vidéo IA « réelle » (Veo est payant). Alternative gratuite : **diaporama animé dessiné à
la main + voix**. L'IA écrit le script et les diapos (serveur de tâches) ; le navigateur dessine chaque diapo sur un
`<canvas>` et encode un **MP4** (WebCodecs + `mp4-muxer`), plus vite que le temps réel sur un
ordinateur récent (plus lent sur téléphone). Voix : Pocket TTS, sur le serveur.

### 4.6 Emploi du temps

> Étude du 23/11/2026, avant le code. Ce qui est en place aujourd'hui (robots en Python, `pronotepy`) :
> [EMPLOI_DU_TEMPS.md](EMPLOI_DU_TEMPS.md).

| Méthode | Réalisme |
|---|---|
| **Lien / fichier `.ics`** | Fiable. Pronote, ADE, HyperPlanning, Celcat… proposent un lien iCal personnel mis à jour en continu. Chaque service a un tutoriel intégré. |
| **Pronote (lycéens)** | Bibliothèque **non officielle** Pawnote (Node). Connexion par **QR code** (aucun mot de passe). Si l'instance Pronote propose l'export iCal (Pronote 2024+), Studoo récupère le **lien iCal officiel** et ne garde rien d'autre ; sinon un **jeton de reconnexion chiffré** (AES-256-GCM, lié à l'utilisateur) est rangé dans le Drive de l'élève. Peut casser à chaque mise à jour de Pronote ; zone grise vis-à-vis des CGU d'Index Éducation. |
| **ENT lycée (5 services)** | Pronote (connecteur), puis École Directe, Skolengo/Kdecole, Oze/ENT régionaux, Monlycée.net : **tutoriel lien iCal** quand le service l'offre ; sinon export via Pronote (la plupart des ENT régionaux y renvoient). |
| **20 grands établissements du supérieur** | Parcours guidé par établissement (lien vers l'ENT, étapes pour obtenir le lien iCal d'ADE / Celcat / HyperPlanning, reconnaissance automatique du logiciel). Les liens ADE ont des dates fixes : Studoo les **fait glisser automatiquement** pour rester à jour. **Pas de connexion CAS par mot de passe** : impossible à tester sans comptes, fragile, et le lien iCal donne le même résultat sans aucun identifiant. |

Création automatique des dossiers de cours à partir des noms de matières de l'EDT.

### 4.7 Stockage / explorateur
Arborescence dans le Drive de l'utilisateur :
`<Nom du site>/<Cours>/<Chapitre>/{PDF, transcriptions .md, fiches, podcasts, vidéos}`.
Explorateur intégré (liste, glisser-déposer, renommer, supprimer → corbeille Drive).

## 5. Hébergement

**Aujourd'hui :** un serveur Contabo (Union européenne) porte le site, l'API, la base Postgres, LiteLLM et le serveur de tâches, avec
Docker et Caddy : [CONTABO.md](CONTABO.md). Adresse : `studoo.bastos.work`.

### Comparaison d'origine (23/11/2026)

> Choix en vigueur avant le 24/12/2026 : Vercel pour le site et l'API, Neon pour la base. Les deux ont été abandonnés.

| Option | Front | Back Python | Inconvénients | Verdict |
|---|---|---|---|---|
| **Vercel (Hobby)** | ✅ | ✅ FastAPI détecté automatiquement, + fonctions Node | Usage non commercial uniquement ; 300 s max par requête | **Recommandé** : un seul projet, un seul domaine `*.vercel.app`, déploiement auto depuis GitHub, pas de mise en veille. |
| Render (free) | ✅ | ✅ | Le back s'endort après 15 min (réveil ~1 min) | Correct, mais lent au premier clic. |
| Cloudflare Pages + Workers | ✅ | ⚠️ Python en bêta | Bibliothèques Python limitées | Très rapide, mais compliqué pour notre back. |
| Netlify | ✅ | ❌ pas de Python | — | Non. |
| Google Cloud Run | ✅ | ✅ | Carte bancaire obligatoire | Non (budget 0 €). |

Base de données retenue à l'époque : **Neon Postgres** gratuit (0,5 Go), branché à Vercel en un clic.

## 6. Sécurité
- HTTPS forcé (Caddy + en-tête HSTS), en-têtes CSP, `X-Content-Type-Options`, etc.
- Toutes les entrées validées côté serveur (Pydantic), tailles maximales imposées.
- Anti-spam : limitation de débit par utilisateur/IP, champ « pot de miel » sur les formulaires.
- Clés (LiteLLM, secret OAuth, clé de chiffrement) uniquement dans les variables d'environnement de l'API et du serveur de tâches ; aucune clé Gemini du site.

## 7. Ce que TU devras faire (je te guiderai pas à pas)
1. Créer un projet Google Cloud, l'écran de consentement OAuth et un identifiant client Web.
2. Installer LiteLLM et le serveur de tâches : voir [CONTABO.md](CONTABO.md).
3. Remplir les variables d'environnement sur le serveur, puis démarrer les conteneurs.
4. Mettre le site à jour à la main après chaque changement : voir [DEPLOIEMENT.md](DEPLOIEMENT.md).

Sources consultées (23/11/2026) : [Pawnote](https://github.com/LiterateInk/Pawnote/blob/index/README.md),
[limites Vercel](https://vercel.com/docs/limits), [offre Hobby](https://vercel.com/docs/accounts/plans/hobby-plan).
