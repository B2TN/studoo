<p align="center">
  <img src="frontend/public/icon-192.png" alt="Logo Studoo : un post-it rose avec deux yeux" width="110">
</p>

<h1 align="center">Studoo</h1>

<p align="center"><strong>Tes cours, au propre.</strong><br>
Un site de révision gratuit pour lycéens et étudiants : transcription de cours, numérisation de feuilles,<br>
fiches, podcasts, vidéos et exercices générés <em>uniquement</em> à partir de tes propres cours, le tout rangé dans ton Google Drive.</p>

<p align="center">
  <a href="https://studoo.bastos.work"><strong>studoo.bastos.work</strong></a> ·
  <a href="docs/ARCHITECTURE.md">Architecture</a> ·
  <a href="docs/SERVICES.md">Services</a> ·
  <a href="docs/SECURITE.md">Sécurité</a> ·
  <a href="docs/LANCEMENT.md">Mise en ligne</a>
</p>

![Page d'accueil de Studoo au style cahier quadrillé](docs/screenshots/accueil.png)

## Ce que fait Studoo

| Outil | Comment |
|---|---|
| 🎙️ **[Enregistrer un cours](https://studoo.bastos.work/outils/transcrire-un-cours)** | Le micro enregistre par tranches de 5 min ; **Whisper** transcrit (Groq gratuit, sinon sur notre serveur), puis **l'audio est effacé**. Le texte ne dit pas qui parle. Jauge de niveau sonore, messages clairs (micro inaccessible, silence, service indisponible). |
| 📷 **Numériser une feuille** | Photo → détection de la feuille → redressement → suppression des ombres → **PDF propre**. Traitement d'image écrit à la main en JavaScript, dans le navigateur. Le texte est lu par une IA de vision gratuite, ou sur notre serveur (Qwen3-VL) si elle est saturée. |
| 🗂️ **Ranger automatiquement** | Après chaque enregistrement ou numérisation, Studoo **devine le cours** (emploi du temps + IA), le chapitre, et **propose un titre**. |
| 📝 **[Fiches de révision](https://studoo.bastos.work/outils/fiche-de-revision-automatique)** | Fiches dessinées à la main (définitions surlignées, formules encadrées, pièges, mini-quiz), exportables en PDF. |
| 🎧 **[Podcasts](https://studoo.bastos.work/outils/podcast-de-revision)** | 10, 20 ou 30 min, dialogue entre une « Narratrice » et un « Narrateur », deux voix générées par IA sur notre serveur (Pocket TTS), écrit par le serveur de tâches : on peut fermer la page. |
| 🎬 **[Vidéos explicatives](https://studoo.bastos.work/outils/video-de-revision)** | Diaporama dessiné, commenté et sous-titré, animé dans le navigateur, exportable en **MP4** (WebCodecs) : format TikTok, YouTube ou long. |
| ✏️ **[Exercices et correction](https://studoo.bastos.work/outils/exercices-et-correction)** | TD, TP, contrôle blanc ou QCM tirés des cours ; corrigé caché ; **correction de la copie en photo** (note /20, erreurs, notions à revoir). |
| 📅 **[Emploi du temps](https://studoo.bastos.work/outils/emploi-du-temps)** | Grille **dessinée à la main**, cours en post-it **à leur heure réelle** (semaine sur PC, jour par jour sur téléphone). **Robots** : Pronote et ENT régionaux (lycées), ADE (vérifié sur un vrai compte) et Celcat (supérieur) ; **expérimentaux, jamais testés sur un vrai compte** : HyperPlanning, Aurion, ADE à identifiants propres. Le mot de passe est oublié après la connexion. À chaque échec : dernier recours `.ics` + signalement de l'établissement. |
| ⚙️ **Admin** | Comptes (supprimer ou **bannir**, journal des actions), établissements signalés, quotas, **services** (tableau de bord et mode d'emploi de chacun), schéma du site. |

<table>
  <tr>
    <td><img src="docs/screenshots/tableau-de-bord.jpg" alt="Tableau de bord : outils en post-it (4 + 3), cours du jour, mes cours"></td>
    <td><img src="docs/screenshots/emploi-du-temps.jpg" alt="Emploi du temps dessiné à la main, cours en post-it placés à leur heure réelle"></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/fiche.jpg" alt="Fiche de révision générée au style cahier"></td>
    <td><img src="docs/screenshots/video.jpg" alt="Vidéo explicative générée au format vertical"></td>
  </tr>
</table>

<p align="center"><img src="docs/screenshots/mobile.jpg" alt="Emploi du temps sur téléphone : un jour à la fois, sélecteur de jours" width="260"></p>

## Choix techniques (et pourquoi)

| Partie | Technologie | Pourquoi |
|---|---|---|
| Site | **HTML, CSS, JavaScript** sans framework, assemblés par **Vite** ; pages publiques pré-générées | Comprendre chaque ligne ; site léger ; contenu lisible par les moteurs et les IA sans JavaScript. |
| Hébergement | Serveur **Contabo** (Union européenne) : **Docker**, et **Caddy** pour le HTTPS | Site, API, base, passerelle d'IA et voix au même endroit ; prix fixe, rien n'est facturé à l'usage. |
| API | **Python 3.12 + FastAPI** | Lisible, rapide, validation automatique des données (Pydantic). |
| Connexion | **Google uniquement** (OAuth 2.0, flux « code »), portées minimales | Un seul compte, qui donne aussi accès au stockage. `drive.file` : Studoo ne voit que ses propres fichiers. |
| Stockage | **Google Drive** de l'utilisateur | Aucun cours sur nos serveurs. |
| IA | **LiteLLM** (passerelle) devant Groq, Cloudflare et OpenRouter ; **Pocket TTS, Whisper, Kokoro, Piper, Qwen3-VL** open source sur notre serveur | 0 €, sans carte : quota épuisé = file d'attente ou message clair, jamais de bascule payante. **Rien n'est envoyé à Google Gemini par défaut** ; un élève peut utiliser *sa* clé pour les fonctionnalités qu'il coche. |
| Tâches longues | **Conteneur Docker** à part, file dans Postgres | Podcasts, vidéos, exercices, corrections pendant que l'élève est absent ; une tâche interrompue reprend à la section où elle s'est arrêtée. |
| Base de données | **Postgres** sur le serveur, SQLite en local, SQLAlchemy Core | Seulement comptes, compteurs, tâches en cours (chiffrées), signalements, bannissements (empreintes). |
| Suivi des erreurs | **Sentry** (facultatif) | Sans aucune donnée personnelle (ni corps de requête, ni variables, ni IP). |

```
Navigateur ──► Google Drive (direct, jeton de l'utilisateur)
    │
    └──► Caddy (HTTPS) ──► /api (FastAPI) ──► LiteLLM ──► Groq → Cloudflare → OpenRouter (offres gratuites)
                                  │                  ├──► Postgres (comptes, compteurs, tâches chiffrées)
                                  │                  └──► Pronote / ENT / ADE / Celcat (robots d'emploi du temps)
                                  └──► file dans Postgres ──► serveur de tâches (voix, Whisper) ──► Drive de l'élève + notification
```

Le détail de chaque service (rôle, offre gratuite, où trouver journaux, quotas et clés, que faire en cas de panne) :
[docs/SERVICES.md](docs/SERVICES.md). Architecture : [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Sécurité et vie privée

Audit avant l'ouverture publique, par gravité (trouvé, corrigé, reste à faire) : [docs/SECURITE.md](docs/SECURITE.md).

- **Aucune clé dans le navigateur** ; clé Gemini facultative d'un élève chiffrée sur le serveur, jamais renvoyée.
- **Session chiffrée** (Fernet) dans un cookie `HttpOnly`, `Secure`, `SameSite=Lax`, revérifiée à chaque requête (compte supprimé ou banni → session coupée) ; **CSRF** bloqué par en-tête dédié.
- **HTTPS forcé**, HSTS, **CSP stricte**, `X-Frame-Options`, `Permissions-Policy`, pas de CORS ouvert.
- **Robots d'emploi du temps** : mot de passe utilisé une fois puis oublié, jamais écrit ni journalisé ; **anti-SSRF** sur chaque requête, redirections comprises.
- **Limites côté serveur** : débit par fonctionnalité, quotas quotidiens par élève et pour tout le site, 5 générations en cours au plus, anti-spam des formulaires.
- **Vie privée** : analytics maison sans cookie, empreintes HMAC au lieu des IP, pages [RGPD](https://studoo.bastos.work/rgpd) et [CGU](https://studoo.bastos.work/cgu) fidèles au code, suppression du compte en un clic.

## Lancer le projet en local

Prérequis : Python 3.12+, Node.js 22.22+ ou 24.15+.

```bash
git clone https://github.com/B2TN/studoo.git
cd studoo

# API Python
python -m venv .venv
.venv/Scripts/activate        # Windows (macOS/Linux : source .venv/bin/activate)
pip install -r requirements-dev.txt
cp .env.example .env          # puis remplis les valeurs (voir le fichier)

# Dépendances JavaScript du site
npm install --prefix frontend
```

Dans deux terminaux :

```bash
uvicorn studoo.main:app --app-dir backend --port 8000 --reload   # API
npm run dev --prefix frontend                                     # site → http://localhost:5173
```

> **Mode démo** : sans identifiants Google, laisse `GOOGLE_CLIENT_ID` vide avec `DEV_LOGIN=1` et `AI_FAKE=1`.
> Remplis quand même `SESSION_SECRET` et `JOB_SECRET` (32 caractères au moins), sinon l'API ne démarre pas.
> Le bouton de connexion ouvre alors une session de démonstration (faux Drive en mémoire, IA factice).
> Ces modes sont automatiquement désactivés hors `localhost`.

## Tests

```bash
cd backend && python -m pytest -q     # API : sessions, CSRF, accès entre élèves, IA, robots, anti-SSRF, bannissements, limites…
cd worker && python -m pytest -q      # serveur de tâches (d'abord : pip install -r worker/requirements.txt)
npm test --prefix frontend            # site : emploi du temps, récupération après déploiement, SEO, inventaire des services…
```

Les tests tournent sur GitHub Actions à chaque envoi sur `main` et à chaque pull request. **Mise en ligne à la main** : le
serveur ne se met pas à jour tout seul depuis GitHub. On y installe une version de `main` dont les tests ont réussi
([docs/DEPLOIEMENT.md](docs/DEPLOIEMENT.md)).

## À configurer soi-même (jamais dans le dépôt)

| Où | Quoi |
|---|---|
| **API** (`.env` du serveur) | `APP_URL`, `SESSION_SECRET`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `DATABASE_URL`, `ADMIN_EMAILS`, `LITELLM_BASE_URL`, `LITELLM_API_KEY`, `STUDOO_TEXT_MODEL`, `STUDOO_VISION_MODEL`, `STUDOO_TRANSCRIPTION_MODEL`, `STUDOO_WHISPER_URL`, `JOB_SECRET`, `VAPID_PUBLIC_KEY` ; facultatifs : `SENTRY_DSN`, `EMAIL_NOTIFICATIONS`, `QUOTA_*` |
| **Serveur de tâches** | `APP_URL`, `DATABASE_URL`, `JOB_SECRET`, `GOOGLE_CLIENT_ID/SECRET`, `LITELLM_*`, `STUDOO_TEXT_MODEL`, `STUDOO_VISION_MODEL`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT` ; facultatifs : `WHISPER_PORT`, `WHISPER_MODEL`, `THREADS`, `SENTRY_DSN`, `BREVO_API_KEY`, `MAIL_FROM` |
| **Google Cloud** | Écran de consentement (production), identifiant client OAuth, API Drive |
| **Google Search Console / Bing** | Vérification du site, envoi du sitemap |

Guides pas à pas : [docs/CONTABO.md](docs/CONTABO.md) (installation sur le serveur), [docs/DEPLOIEMENT.md](docs/DEPLOIEMENT.md) (connexion Google, mises à jour) et [docs/LANCEMENT.md](docs/LANCEMENT.md) (ouverture publique).

## Limites connues

- Offres gratuites partagées par tout le site : environ 100 demandes d'écriture par jour chez Groq, 10 000 Neurons chez Cloudflare, 50 demandes chez OpenRouter ; 2 h de son transcrites par jour chez Groq, puis Whisper sur le serveur. Au-delà, les tâches attendent.
- Un seul serveur sans carte graphique : une tâche à la fois, un podcast de 10 minutes prend plusieurs minutes.
- Les connecteurs d'emploi du temps sont non officiels et peuvent cesser de marcher ; le lien `.ics` reste toujours possible.
- Les contenus générés par une IA peuvent contenir des erreurs.

## Licence et crédits

Code sous licence **GNU GPL v3 ou ultérieure** (voir [LICENSE.md](LICENSE.md)).

Icônes [Tabler](https://tabler.io/icons) (MIT) · polices Patrick Hand, Gochi Hand et Atkinson Hyperlegible (SIL OFL) ·
[pdf-lib](https://pdf-lib.js.org) (MIT) · [PDF.js](https://mozilla.github.io/pdf.js/) (Apache 2.0) · [mp4-muxer](https://github.com/Vanilagy/mp4-muxer) (MIT) ·
[pronotepy](https://github.com/bain3/pronotepy) (MIT) · [Sentry SDK](https://github.com/getsentry/sentry-javascript) (MIT) ·
modèle [Qwen3-VL](https://huggingface.co/Qwen) (Apache 2.0) · [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT) · voix [Pocket TTS](https://huggingface.co/kyutai/pocket-tts) par Kyutai (poids [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.fr)), à partir d'enregistrements [LibriVox](https://librivox.org) du domaine public · voix de secours [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) (Apache 2.0) et [Piper « upmc »](https://huggingface.co/rhasspy/piper-voices) (locuteur Pierre, CC BY-SA 4.0) · fonctionnement d'Aurion compris grâce à
[ISENpy](https://github.com/CorentinMre/ISENpy) (MIT) et [Python-Planning-Aurion](https://github.com/Balth-D/Python-Planning-Aurion) (Apache 2.0), sans code recopié.
Studoo n'est affilié ni à Google, ni à Groq, ni à Cloudflare, ni à OpenRouter, ni à Index Éducation, ni aux établissements cités. Site édité par **BastosDev**.
