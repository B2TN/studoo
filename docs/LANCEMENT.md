# Ouvrir Studoo à tout le monde : étapes manuelles (itération 7)

> Mis à jour le 24/12/2026 : le site public est <https://studoo.bastos.work>, sur le serveur Contabo ([CONTABO.md](CONTABO.md)).
> Avant cette date, il était chez Vercel et Azure.

Tout ce qui pouvait être fait dans le code l'est. Restent les actions dans des consoles en ligne, que **toi seul**
peux faire. Suis-les **dans cet ordre**. Coût de ces étapes : **0 €**.

## 1. Sécurité d'abord : fermer les anciens services (10 min)

Les clés Azure AI Speech et Azure OpenAI d'avant le 24/12/2026 ont transité par la conversation de développement.

1. Portail Azure : vérifie que le groupe de ressources de Studoo est bien **supprimé** ; ses clés ne marchent plus après.
2. Google Cloud → *Clients* : retire l'ancienne adresse `studoo-app.vercel.app` des origines autorisées (étape 3c).
3. Retire les anciennes variables listées dans [CONTABO.md](CONTABO.md), section 2, des fichiers du serveur et de ton PC.

## 2. Sentry : suivi des erreurs (10 min)

1. Crée un compte sur <https://sentry.io> en choisissant la région **EU (Frankfurt)** pour les données.
2. Crée un projet (plateforme « Python » ; il recevra aussi les erreurs du site) nommé `studoo`.
3. **Obligatoire avant d'activer** : *Settings → Security & Privacy* → coche **Prevent Storing of IP Addresses**
   et laisse **Data Scrubber** activé (la page RGPD annonce qu'aucune adresse IP n'est gardée).
4. Copie le **DSN** (*Settings → Client Keys*). Ajoute-le (`SENTRY_DSN`) dans les variables de l'API et du serveur de tâches, sur le
   serveur, puis relance les deux conteneurs. Tant que `SENTRY_DSN` est vide, rien n'est envoyé.

## 3. Google : connexion ouverte à tous (30 min + 2 à 3 jours d'attente)

Bonne nouvelle : Studoo ne demande que des **portées non sensibles** (`openid`, `email`, `profile`,
`https://www.googleapis.com/auth/drive.file`). Le passage en production **ne déclenche pas d'examen** par Google
(pas de vidéo ni d'audit de sécurité obligatoires). Seule la **vérification de la marque** (nom + logo sur l'écran
de connexion) demande quelques jours ; sans elle, tout le monde peut déjà se connecter, mais l'écran affiche l'adresse
du site au lieu de « Studoo ».

### 3a. Adresse d'assistance

Google n'accepte comme « adresse d'assistance » qu'un **compte Google** (ou un groupe Google) qui a accès au projet :

1. Crée un compte Google **avec l'adresse d'assistance choisie** : <https://accounts.google.com/signup> → « Utiliser mon adresse
   e-mail actuelle » (Google t'envoie un code pour la vérifier).
2. Google Cloud → *IAM et administration → IAM* → **Accorder l'accès** à cette adresse, rôle **Propriétaire**
   (ou Éditeur).

### 3b. Search Console : prouver que le site est à toi (nécessaire pour la vérification de la marque)

1. <https://search.google.com/search-console> → **Ajouter une propriété** → **Préfixe de l'URL** :
   `https://studoo.bastos.work/`.
2. Méthode **Balise HTML** : copie la balise `<meta name="google-site-verification" content="…">` et **envoie-la-moi**
   (ou colle-la dans `frontend/index.html`, juste après `<meta name="theme-color" …>`), puis mets le site à jour
   ([DEPLOIEMENT.md](DEPLOIEMENT.md), section 3) et clique sur **Valider**.
3. Utilise le **même compte Google** que celui qui gère le projet Google Cloud.
4. *Sitemaps* → ajoute `sitemap.xml`. *Inspection de l'URL* → `https://studoo.bastos.work/` → **Demander l'indexation**
   (puis une page outil, par exemple `/outils/fiche-de-revision-automatique`).

### 3c. Google Auth Platform (console Google Cloud)

<https://console.cloud.google.com/auth/overview>, dans le projet Studoo :

1. **Branding** :
   - Nom de l'application : `Studoo`
   - Adresse d'assistance : celle de l'étape 3a
   - Logo : `docs/lancement/logo-google-120.png` (120 × 120)
   - Page d'accueil : `https://studoo.bastos.work/`
   - Règles de confidentialité : `https://studoo.bastos.work/rgpd`
   - Conditions d'utilisation : `https://studoo.bastos.work/cgu`
   - Domaines autorisés : `bastos.work`
   - Contact développeur : la même adresse
2. **Data access** : vérifie qu'il n'y a **que** `openid`, `.../auth/userinfo.email`, `.../auth/userinfo.profile` et
   `.../auth/drive.file`. Si une justification est demandée pour `drive.file`, colle :
   > Studoo enregistre les cours de l'élève (transcriptions, PDF, fiches, podcasts, vidéos) dans un dossier « Studoo »
   > de son propre Google Drive, et relit uniquement ces fichiers. Avec drive.file, l'application ne voit que les fichiers
   > qu'elle a créés ou que l'élève ouvre avec elle, jamais le reste de son Drive. Aucun cours n'est stocké sur nos serveurs.
3. **Clients** → ton identifiant OAuth Web : origines JavaScript autorisées `https://studoo.bastos.work`
   (et `http://localhost:5173` pour le développement). Aucune URI de redirection n'est nécessaire (mode popup).
4. **Audience** → **Publier l'application** → « En production ». À partir de là, **n'importe quel compte Google** peut se connecter.
5. **Branding → Vérifier la marque** (« Verify branding »). Réponse sous 2 à 3 jours ouvrés, par e-mail.

**Vidéo de démonstration** : non exigée pour des portées non sensibles. Si Google en demande une quand même, script (1 min 30) :
1. Page d'accueil `https://studoo.bastos.work/`, clic sur « Se connecter avec Google ».
2. Écran de consentement : montrer le nom de l'application et la portée Drive (« fichiers créés par Studoo uniquement »).
3. Tableau de bord → « Créer une fiche » → choisir un cours → la fiche s'affiche.
4. Ouvrir Google Drive dans un autre onglet : montrer le dossier « Studoo » et la fiche créée (et rien d'autre).
5. Réglages → « Supprimer mon compte » (montrer, sans valider) ; liens RGPD et CGU en bas de page.

## 4. Bing Webmaster Tools (5 min)

<https://www.bing.com/webmasters> → **Importer depuis Google Search Console** (le plus simple : propriété et sitemap
repris automatiquement). Bing alimente aussi plusieurs assistants d'IA (Copilot, etc.).

## 5. GitHub (5 min)

Le dépôt `B2TN/studoo` est déjà public, et l'audit n'y a trouvé **aucun secret** (voir `docs/SECURITE.md`).

1. *Settings → General* : description « Site de révision gratuit : transcription, fiches, podcasts, vidéos à partir de
   tes cours » ; site web `https://studoo.bastos.work` ; sujets `education`, `fastapi`, `vite`, `pwa`.
2. *Settings → Code security* : active **Dependabot alerts**, **Dependabot security updates** et **Secret scanning
   (push protection)** — gratuits pour un dépôt public.
3. Avant chaque mise à jour du serveur, vérifie dans l'onglet *Actions* que les tests ont réussi : rien ne le fait à ta place.

## 6. Facultatif

- **E-mail de secours** (si les notifications sont refusées) : compte Brevo gratuit, `BREVO_API_KEY` et `MAIL_FROM`
  sur le serveur de tâches, puis `EMAIL_NOTIFICATIONS=1` sur l'API. Pense à retirer la mention « pas encore activé » de la
  page RGPD (ou demande-le-moi).

## Récapitulatif des coûts

| Élément | Coût |
|---|---|
| GitHub, Sentry (offres gratuites), Search Console, Bing | 0 € |
| IA du site (offres gratuites, par LiteLLM) et voix locales | 0 € |
| Serveur Contabo | loué au mois, prix fixe, rien n'est facturé à l'usage |
| Passage en production Google, vérification de la marque | 0 € |
