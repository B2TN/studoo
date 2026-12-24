# Mettre Studoo en ligne

> Le site tourne sur le serveur Contabo, à l'adresse <https://studoo.bastos.work>. Ce guide couvre les comptes extérieurs et les
> mises à jour ; l'installation du serveur est dans [CONTABO.md](CONTABO.md). Avant le 24/12/2026, le site était hébergé chez
> Vercel avec une base Neon : ces étapes ont été retirées (elles restent dans l'historique Git).

## 1. Google Cloud : connexion Google

1. Va sur <https://console.cloud.google.com/> et crée un projet « Studoo ».
2. **API et services → Bibliothèque** : active **Google Drive API**.
3. **API et services → Écran de consentement OAuth** (« Google Auth Platform ») :
   - Type d'utilisateur : **Externe** ; nom de l'appli : Studoo ; logo : `frontend/public/icon-512.png`.
   - Domaine de l'appli : page d'accueil `https://studoo.bastos.work`, règles de confidentialité `https://studoo.bastos.work/rgpd`, conditions `https://studoo.bastos.work/cgu`.
   - **Accès aux données (scopes)** : `openid`, `.../auth/userinfo.email`, `.../auth/userinfo.profile`, `.../auth/drive.file`.
   - **Audience** : laisse le statut **« En test »** et ajoute ton adresse Gmail (et celles de tes testeurs, 100 max) dans **Utilisateurs test**.
4. **Clients → Créer un client** : type **Application Web**.
   - Origines JavaScript autorisées : `https://studoo.bastos.work` et `http://localhost:5173`.
   - (Aucune URI de redirection n'est nécessaire : Studoo utilise le mode « popup ».)
   - Note l'**ID client** et le **code secret**.

> En mode « test », les connexions expirent au bout de 7 jours (il suffit de se reconnecter).
> Pour ouvrir au public : **Audience → Publier l'application**, voir [LANCEMENT.md](LANCEMENT.md).

## 2. Serveur : variables, IA, base et démarrage

Tout est dans [CONTABO.md](CONTABO.md) : modèles LiteLLM, variables de l'API et du serveur de tâches, voix, ordre de démarrage.

- Le site n'utilise **aucune clé Gemini** ni aucun service payant.
- La base est un Postgres installé sur le serveur (`DATABASE_URL`). Les tables sont créées automatiquement au premier lancement.
- `SESSION_SECRET` et `JOB_SECRET` : une valeur différente pour chacun, créée avec
  `python -c "import secrets; print(secrets.token_urlsafe(48))"`.

## 3. Mettre à jour le site

**Un `git push` ne met pas le site à jour** : le serveur ne suit pas GitHub tout seul.

1. Attends que les tests GitHub Actions de `main` réussissent pour le commit voulu.
2. Sur le serveur, récupère ce commit, reconstruis les conteneurs concernés (site, API, serveur de tâches), puis relance-les dans
   l'ordre de [CONTABO.md](CONTABO.md), section 5. Commandes exactes : `[À COMPLÉTER: procédure de mise à jour utilisée sur le serveur]`
3. Fais les contrôles ci-dessous.

Une modification de documentation seule ne demande aucune mise à jour du serveur. L'image du serveur de tâches est aussi construite
par GitHub Actions et publiée sur `ghcr.io` ([worker-image.yml](../.github/workflows/worker-image.yml)).

## 4. Référencement Google (Search Console)

1. <https://search.google.com/search-console> → **Ajouter une propriété** → « Préfixe de l'URL » : `https://studoo.bastos.work/`.
2. Méthode de validation **Balise HTML** : copie la balise `<meta name="google-site-verification" ...>`
   dans le `<head>` de `frontend/index.html`, mets le site à jour (section 3), puis clique sur **Valider**.
3. **Sitemaps** → ajoute `sitemap.xml`.
4. **Inspection de l'URL** → `https://studoo.bastos.work/` → **Demander l'indexation**.

## Vérifier après la mise en ligne

- `https://studoo.bastos.work/api/health` répond `{"ok": true, ...}`.
- Connexion Google → le dossier « Studoo » apparaît dans ton Drive.
- `/admin` et `/analytics` sont accessibles avec l'adresse de `ADMIN_EMAILS`, et refusés aux autres.
