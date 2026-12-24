# Services utilisés par Studoo

> Fichier généré par `frontend/scripts/services-doc.mjs` à partir de `frontend/src/lib/services.js`
> (la même liste que la section « Services » de la page admin). Ne pas modifier à la main.
> Aucune clé ni aucun secret ici : seulement à quoi sert chaque service et où trouver sa configuration.

## Comment tout le site fonctionne

1. **Navigateur de l'élève** — Pages et application (HTML/CSS/JS) servies par le serveur Contabo. Les cours ne passent jamais par nos serveurs pour être stockés.
2. **Connexion Google** — Google vérifie l'identité ; l'API garde la session dans un cookie chiffré (30 jours) et vérifie le compte à chaque requête.
3. **API Studoo (Contabo)** — Petites tâches en direct : transcription, rangement, fiches et PDF par LiteLLM, robots d'emploi du temps.
4. **Base Postgres** — Comptes, compteurs, tâches en attente (chiffrées), signalements, bannissements (empreintes).
5. **Serveur de tâches (Contabo)** — Prend les tâches une par une : écrit les scripts (LiteLLM), les fait lire par des voix locales, lit les photos, attend si les IA gratuites sont saturées.
6. **Google Drive de l'élève** — Destination finale de tout : transcriptions, PDF, fiches, podcasts, vidéos, exercices, dans le dossier « Studoo ».

## Inventaire

| Service | Rôle | Offre gratuite et limites |
|---|---|---|
| [Contabo (serveur studoo)](https://my.contabo.com/) | Héberge le site, l'API, la base, LiteLLM et le serveur de tâches | Serveur loué au mois par l'éditeur, prix fixe : 6 vCPU, 12 Go de mémoire, 100 Go de disque, sans carte graphique. Rien n'est facturé à l'usage. |
| [Postgres](https://www.postgresql.org/docs/) | Base de données : comptes, compteurs, tâches en cours, signalements, bannissements | Logiciel libre, installé sur le serveur Contabo. |
| [Google Cloud (connexion Google + API Drive)](https://console.cloud.google.com/auth/overview) | Se connecter avec Google ; ranger les cours dans le Drive de l'élève | Gratuit. Portées demandées : openid, email, profile et drive.file (non sensible : Studoo ne voit que ses propres fichiers). Quota Drive : 12 000 requêtes/min par projet. |
| [LiteLLM (passerelle des IA)](https://docs.litellm.ai/docs/proxy/configs) | Reçoit toutes les demandes de texte, de vision et de transcription | Logiciel libre, installé sur le serveur Contabo. |
| [Groq](https://console.groq.com/) | Premier choix : écriture, lecture des photos, transcription | Offre gratuite sans carte : environ 8 000 jetons/min et 100 demandes/jour par modèle ; transcription : 30 min de son par heure, 2 h par jour. Chiffres exacts dans la console. |
| [Cloudflare Workers AI](https://dash.cloudflare.com/) | Écriture quand Groq est saturé | 10 000 Neurons par jour, sans carte. |
| [OpenRouter](https://openrouter.ai/activity) | Écriture, dernier recours | 50 demandes par jour sur les modèles gratuits. |
| [Serveur de tâches (conteneur studoo-worker)](https://github.com/B2TN/studoo/blob/main/docs/CONTABO.md) | Fabrique podcasts, vidéos, exercices, corrections et lectures de photos ; voix et Whisper de secours | Tourne sur le serveur Contabo, sans service extérieur pour les voix. |
| [GitHub](https://github.com/B2TN/studoo) | Code (portfolio public), tests automatiques, image du serveur de tâches | Gratuit pour un dépôt public : Actions illimitées, Packages (ghcr.io) gratuits pour le public. |
| [Sentry](https://sentry.io/) | Suivi des erreurs du site, de l'API et du serveur de tâches | Offre Developer gratuite : 5 000 erreurs/mois, 1 utilisateur, historique de 30 jours. |
| [Google Search Console et Bing Webmaster Tools](https://search.google.com/search-console) | Référencement : indexation, sitemap, erreurs d'exploration | Gratuits. |
| [Notifications web (VAPID)](https://developer.mozilla.org/fr/docs/Web/API/Push_API) | Prévenir l'élève quand une génération est prête | Gratuit (services de notification des navigateurs : Google, Mozilla, Apple). |
| [Brevo (e-mail de secours) — non activé](https://app.brevo.com/) | E-mail « c'est prêt » si les notifications sont refusées | Offre gratuite : 300 e-mails/jour. Aujourd'hui NON configuré : aucun e-mail n'est envoyé. |
| [Annuaires publics (data.gouv)](https://data.education.gouv.fr/explore/dataset/fr-en-annuaire-education/) | Trouver son lycée ou son université | Gratuits, sans clé (licence ouverte). |
| [Hugging Face (modèles open source)](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct) | Téléchargement des modèles : Pocket TTS (voix), Kokoro et Piper (voix de secours), Whisper et Qwen3-VL (secours pour les photos) | Gratuit. Pocket TTS (poids CC BY 4.0) demande un compte et un jeton de lecture, une seule fois ; les autres modèles, aucun compte. |
| [Google Gemini (clés personnelles des élèves)](https://aistudio.google.com/apikey) | Option : un élève peut utiliser SA clé pour certaines fonctionnalités | Gratuit pour l'élève (quota de son compte Google). Aucune clé du site. |

## Contabo (serveur studoo)

- **Rôle :** Héberge le site, l'API, la base, LiteLLM et le serveur de tâches
- **Fonctionnement :** Caddy reçoit les visites en HTTPS et les transmet au site et à l'API. LiteLLM, le serveur de tâches et la base ne sont joignables que depuis le serveur.
- **Offre gratuite :** Serveur loué au mois par l'éditeur, prix fixe : 6 vCPU, 12 Go de mémoire, 100 Go de disque, sans carte graphique. Rien n'est facturé à l'usage.
- **Configuration (sans secrets) :** Docker Compose et Caddy, sur le serveur. Variables et ordre de démarrage : docs/CONTABO.md.
- **Où trouver quoi :** [Espace client](https://my.contabo.com/)
- **En cas de panne :** Site inaccessible : vérifie l'état du serveur dans l'espace client, puis « docker compose ps » et les journaux des conteneurs.

## Postgres

- **Rôle :** Base de données : comptes, compteurs, tâches en cours, signalements, bannissements
- **Fonctionnement :** L'API et le serveur de tâches y lisent et écrivent les données de service. Les cours ne sont jamais dans la base : ils sont dans le Drive de chaque élève.
- **Offre gratuite :** Logiciel libre, installé sur le serveur Contabo.
- **Configuration (sans secrets) :** DATABASE_URL (API et serveur de tâches). Les tables se créent toutes seules au premier lancement (backend/studoo/db.py).
- **Où trouver quoi :** [Documentation](https://www.postgresql.org/docs/)
- **En cas de panne :** Erreurs 500 partout : conteneur de la base arrêté, disque plein ou variable DATABASE_URL fausse.

## Google Cloud (connexion Google + API Drive)

- **Rôle :** Se connecter avec Google ; ranger les cours dans le Drive de l'élève
- **Fonctionnement :** Le bouton « Se connecter avec Google » ouvre la fenêtre de Google ; l'API échange le code contre des jetons (le secret reste côté serveur). Le navigateur parle ensuite directement à Google Drive avec un jeton court.
- **Offre gratuite :** Gratuit. Portées demandées : openid, email, profile et drive.file (non sensible : Studoo ne voit que ses propres fichiers). Quota Drive : 12 000 requêtes/min par projet.
- **Configuration (sans secrets) :** GOOGLE_CLIENT_ID et GOOGLE_CLIENT_SECRET (API). Console : Google Auth Platform → Clients (origines autorisées), Branding (nom, logo, liens), Audience (production), Data access (portées).
- **Où trouver quoi :** [Écran de consentement / Branding](https://console.cloud.google.com/auth/branding) · [Identifiants OAuth](https://console.cloud.google.com/auth/clients) · [Quotas de l'API Drive](https://console.cloud.google.com/apis/api/drive.googleapis.com/quotas)
- **En cas de panne :** « Accès bloqué » à la connexion : vérifie l'audience (production) et les origines autorisées. Drive en erreur : google.com/appsstatus.

## LiteLLM (passerelle des IA)

- **Rôle :** Reçoit toutes les demandes de texte, de vision et de transcription
- **Fonctionnement :** Studoo ne parle qu'à LiteLLM, qui essaie Groq, puis Cloudflare, puis OpenRouter. Quota épuisé : la tâche attend ou l'élève reçoit un message ; aucune bascule payante.
- **Offre gratuite :** Logiciel libre, installé sur le serveur Contabo.
- **Configuration (sans secrets) :** LITELLM_BASE_URL et LITELLM_API_KEY (API et serveur de tâches). Modèles : STUDOO_TEXT_MODEL, STUDOO_VISION_MODEL, STUDOO_TRANSCRIPTION_MODEL. Les clés des fournisseurs restent dans LiteLLM.
- **Où trouver quoi :** [Documentation](https://docs.litellm.ai/docs/proxy/configs)
- **En cas de panne :** « L'IA de Studoo ne répond pas » : conteneur litellm arrêté ou mauvaise adresse. « Pas encore configurée » : LITELLM_API_KEY absente.

## Groq

- **Rôle :** Premier choix : écriture, lecture des photos, transcription
- **Fonctionnement :** Reçoit le texte des cours choisis, les photos ou le son à traiter, sans compte ni e-mail.
- **Offre gratuite :** Offre gratuite sans carte : environ 8 000 jetons/min et 100 demandes/jour par modèle ; transcription : 30 min de son par heure, 2 h par jour. Chiffres exacts dans la console.
- **Configuration (sans secrets) :** Clé dans LiteLLM seulement. Modèles : openai/gpt-oss-120b (texte), qwen/qwen3.8-27b (vision), Whisper (transcription).
- **Où trouver quoi :** [Limites du compte](https://console.groq.com/settings/limits) · [Conservation des données (activer Zero Data Retention)](https://console.groq.com/settings/data-controls)
- **En cas de panne :** Quota épuisé : le texte passe à Cloudflare puis OpenRouter, la transcription et les photos au serveur de Studoo.

## Cloudflare Workers AI

- **Rôle :** Écriture quand Groq est saturé
- **Fonctionnement :** Reçoit le texte des cours choisis quand Groq refuse la demande.
- **Offre gratuite :** 10 000 Neurons par jour, sans carte.
- **Configuration (sans secrets) :** Clé dans LiteLLM seulement. Modèle : mistral-small-3.1-24b-instruct.
- **Où trouver quoi :** [Tableau de bord](https://dash.cloudflare.com/)
- **En cas de panne :** Quota épuisé : LiteLLM passe à OpenRouter.

## OpenRouter

- **Rôle :** Écriture, dernier recours
- **Fonctionnement :** Transmet la demande à un hébergeur qui annonce ne pas conserver les données.
- **Offre gratuite :** 50 demandes par jour sur les modèles gratuits.
- **Configuration (sans secrets) :** Clé dans LiteLLM seulement. Modèle : z-ai/glm-5.3:free, avec « zdr: true » et « data_collection: deny » imposés.
- **Où trouver quoi :** [Activité](https://openrouter.ai/activity)
- **En cas de panne :** Quota épuisé : les tâches attendent, les demandes en direct reçoivent « les IA gratuites sont saturées ».

## Serveur de tâches (conteneur studoo-worker)

- **Rôle :** Fabrique podcasts, vidéos, exercices, corrections et lectures de photos ; voix et Whisper de secours
- **Fonctionnement :** Lit la file dans la base toutes les 5 secondes, une tâche à la fois. Écrit le script par sections, le fait lire phrase par phrase par des voix locales (Pocket TTS) contrôlées par Whisper, range le résultat dans le Drive, prévient l'élève.
- **Offre gratuite :** Tourne sur le serveur Contabo, sans service extérieur pour les voix.
- **Configuration (sans secrets) :** Mêmes variables LITELLM_* et STUDOO_* que l'API, plus JOB_SECRET, WHISPER_PORT, WHISPER_MODEL, MODELS_DIR, THREADS et POCKET_*.
- **Où trouver quoi :** [Guide](https://github.com/B2TN/studoo/blob/main/docs/CONTABO.md)
- **En cas de panne :** Générations bloquées « en file d'attente » : IA saturées (reprise automatique) ou conteneur arrêté (regarde son état de santé et ses journaux). « Voix de secours » sur un podcast : Pocket TTS ou un état de voix manque.

## GitHub

- **Rôle :** Code (portfolio public), tests automatiques, image du serveur de tâches
- **Fonctionnement :** Chaque envoi lance les tests ; le serveur de tâches utilise l'image construite par Actions.
- **Offre gratuite :** Gratuit pour un dépôt public : Actions illimitées, Packages (ghcr.io) gratuits pour le public.
- **Configuration (sans secrets) :** .github/workflows/tests.yml (tests à chaque envoi), worker-image.yml (image du serveur de tâches). Aucun secret dans le dépôt.
- **Où trouver quoi :** [Tests (Actions)](https://github.com/B2TN/studoo/actions) · [Alertes de sécurité](https://github.com/B2TN/studoo/security) · [Réglages du dépôt](https://github.com/B2TN/studoo/settings)
- **En cas de panne :** Tests rouges : ouvre le dernier run dans Actions pour voir le test qui échoue.

## Sentry

- **Rôle :** Suivi des erreurs du site, de l'API et du serveur de tâches
- **Fonctionnement :** Quand un bug inattendu se produit, une fiche technique (type d'erreur, fichier, ligne, page sans identifiants) part chez Sentry ; jamais de contenu de cours, de mot de passe, d'identité ni d'adresse IP.
- **Offre gratuite :** Offre Developer gratuite : 5 000 erreurs/mois, 1 utilisateur, historique de 30 jours.
- **Configuration (sans secrets) :** SENTRY_DSN (API et serveur de tâches). Vide = désactivé. Réglage du projet : « Prevent Storing of IP Addresses » activé.
- **Où trouver quoi :** [Erreurs (Issues)](https://sentry.io/issues/) · [Quotas et facturation](https://sentry.io/settings/billing/)
- **En cas de panne :** Sentry en panne : aucun effet sur le site (l'envoi des erreurs est simplement perdu).

## Google Search Console et Bing Webmaster Tools

- **Rôle :** Référencement : indexation, sitemap, erreurs d'exploration
- **Fonctionnement :** Ils indiquent quelles pages sont indexées, avec quelles recherches on arrive sur Studoo, et signalent les erreurs.
- **Offre gratuite :** Gratuits.
- **Configuration (sans secrets) :** Vérification par balise <meta> dans les pages (google-site-verification, msvalidate.01) ; sitemap : /sitemap.xml.
- **Où trouver quoi :** [Google Search Console](https://search.google.com/search-console) · [Bing Webmaster Tools](https://www.bing.com/webmasters)
- **En cas de panne :** Pages non indexées : Search Console → Inspection de l'URL → Demander l'indexation.

## Notifications web (VAPID)

- **Rôle :** Prévenir l'élève quand une génération est prête
- **Fonctionnement :** Avec l'accord de l'élève, son navigateur donne une adresse d'abonnement ; le serveur de tâches y envoie « c'est prêt ».
- **Offre gratuite :** Gratuit (services de notification des navigateurs : Google, Mozilla, Apple).
- **Configuration (sans secrets) :** VAPID_PUBLIC_KEY (API) ; VAPID_PRIVATE_KEY et VAPID_SUBJECT (variables du serveur de tâches).
- **Où trouver quoi :** [Aucun tableau de bord](https://developer.mozilla.org/fr/docs/Web/API/Push_API)
- **En cas de panne :** Plus de notifications : vérifie que les clés VAPID n'ont pas changé (sinon chaque élève doit réactiver).

## Brevo (e-mail de secours) — non activé

- **Rôle :** E-mail « c'est prêt » si les notifications sont refusées
- **Fonctionnement :** Le serveur de tâches envoie l'e-mail par l'API de Brevo quand l'élève n'a pas de notification active.
- **Offre gratuite :** Offre gratuite : 300 e-mails/jour. Aujourd'hui NON configuré : aucun e-mail n'est envoyé.
- **Configuration (sans secrets) :** Pour l'activer : BREVO_API_KEY et MAIL_FROM dans les variables du serveur de tâches, puis EMAIL_NOTIFICATIONS=1 sur l'API (le site promet alors l'e-mail).
- **Où trouver quoi :** [Tableau de bord Brevo](https://app.brevo.com/)
- **En cas de panne :** —

## Annuaires publics (data.gouv)

- **Rôle :** Trouver son lycée ou son université
- **Fonctionnement :** Seul le nom tapé dans la recherche y est envoyé.
- **Offre gratuite :** Gratuits, sans clé (licence ouverte).
- **Configuration (sans secrets) :** Adresses dans backend/studoo/routes/timetable.py (lycées) et services/higher.py (supérieur).
- **Où trouver quoi :** [Annuaire de l'Éducation nationale](https://data.education.gouv.fr/explore/dataset/fr-en-annuaire-education/) · [Établissements du supérieur](https://data.enseignementsup-recherche.gouv.fr/explore/dataset/fr-esr-principaux-etablissements-enseignement-superieur/)
- **En cas de panne :** Recherche d'établissement vide : le service public est peut-être en maintenance ; le dernier recours (.ics) marche toujours.

## Hugging Face (modèles open source)

- **Rôle :** Téléchargement des modèles : Pocket TTS (voix), Kokoro et Piper (voix de secours), Whisper et Qwen3-VL (secours pour les photos)
- **Fonctionnement :** Téléchargés une seule fois par le serveur de tâches, puis exécutés sur sa propre machine : aucune donnée n'est envoyée à Hugging Face.
- **Offre gratuite :** Gratuit. Pocket TTS (poids CC BY 4.0) demande un compte et un jeton de lecture, une seule fois ; les autres modèles, aucun compte.
- **Configuration (sans secrets) :** POCKET_MODEL, OCR_MODEL, WHISPER_MODEL (worker/studoo_worker/settings.py) ; modèles gardés dans MODELS_DIR sur le serveur de tâches.
- **Où trouver quoi :** [Pocket TTS](https://huggingface.co/kyutai/pocket-tts) · [Qwen3-VL-2B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct) · [Whisper small (CTranslate2)](https://huggingface.co/Systran/faster-whisper-small)
- **En cas de panne :** Premier téléchargement impossible : les voix et les secours échouent avec un message ; réessaie plus tard.

## Google Gemini (clés personnelles des élèves)

- **Rôle :** Option : un élève peut utiliser SA clé pour certaines fonctionnalités
- **Fonctionnement :** Utilisé seulement pour les fonctionnalités cochées par l'élève dans ses réglages.
- **Offre gratuite :** Gratuit pour l'élève (quota de son compte Google). Aucune clé du site.
- **Configuration (sans secrets) :** Clés chiffrées dans la table user_keys (jamais lisibles sans SESSION_SECRET).
- **Où trouver quoi :** [Google AI Studio (pour les élèves)](https://aistudio.google.com/apikey)
- **En cas de panne :** Erreur Gemini : l'élève peut repasser sur les outils de Studoo dans Réglages.
