# Préparation du pilote — points ouverts

Mise à jour : 20 décembre 2026.

Statut : prototype fonctionnel, **données fictives uniquement**. Ce document
liste les points qui ne peuvent pas être entièrement clos dans le dépôt et la
procédure recommandée pour chacun. Le guide de déploiement et d’activation des
services payants figure dans `docs/deployment.md`.

## 1. Antivirus des documents

**Statut : intégration validée contre un démon ClamAV réel le 20 décembre 2026,
désactivée par défaut en développement.**

- Le client ClamAV est dans `backend/apps/documents/antivirus.py`. Il utilise le
  protocole INSTREAM du démon ClamAV et uniquement la bibliothèque standard
  Python : aucune dépendance Python supplémentaire.
- L’analyse a lieu **avant** le chiffrement et l’écriture en base.
- Si `CLAMAV_HOST` est vide, l’analyse est ignorée. C’est le réglage de
  développement du prototype.
- Si `CLAMAV_HOST` est défini mais que le démon est injoignable ou répond de
  façon inattendue, l’envoi est refusé avec un HTTP 503 : l’application ne
  stocke jamais un document non analysé en mode configuré.
- Un document détecté comme infecté est refusé avec un HTTP 400 générique,
  sans exposer le nom du fichier ni le contenu.

### Activer ClamAV en local

```bash
docker compose --profile antivirus up -d clamav
```

Puis, dans `.env` (l’API tourne sur l’hôte) :

```dotenv
CLAMAV_HOST=127.0.0.1
CLAMAV_PORT=3310
CLAMAV_TIMEOUT=10
```

Le premier démarrage du conteneur télécharge la base de signatures ; prévoir
quelques minutes et vérifier les journaux du conteneur.

### Avant le pilote

- Déployer un démon ClamAV accessible par l’API et définir `CLAMAV_HOST` dans
  l’environnement de production.
- Superviser la disponibilité du démon : une panne bloque les envois (comportement
  volontaire de refus par défaut).
- Mettre à jour les signatures automatiquement et vérifier régulièrement leur
  fraîcheur.
- Tester un fichier EICAR dans un environnement de recette, jamais avec une
  donnée médicale réelle.

Tests automatisés : `backend/apps/documents/tests/test_antivirus.py` et
`backend/apps/documents/tests/test_documents.py`.

### Validation réelle effectuée

Contre le conteneur `clamav/clamav:stable` démarré via le profil Docker :

```text
clean PDF -> accepted
EICAR -> detected (VirusDetected)
unreachable daemon -> refused (AntivirusUnavailable)
```

Conclusion : un document propre est accepté, le fichier de test EICAR est
détecté et refusé, et un démon configuré mais injoignable provoque un refus
(HTTP 503) au lieu d’un stockage non analysé.

## 1 bis. SMS transactionnels (PAT-09)

**Statut : transport prêt et testé, désactivé par défaut.**

- Client : `backend/apps/notifications/sms.py`, bibliothèque standard uniquement.
- Fournisseurs configurables par `SMS_PROVIDER` :
  - `twilio` : `SMS_ACCOUNT_SID`, `SMS_API_KEY` (auth token), `SMS_SENDER` ;
  - `vonage` : `SMS_API_KEY`, `SMS_API_SECRET`, `SMS_SENDER` ;
  - `generic` : agrégateur marocain exposant une API JSON — `SMS_API_URL`
    (HTTPS obligatoire), `SMS_API_KEY` (jeton Bearer), `SMS_SENDER`. Corps
    envoyé : `{"to": "+212...", "sender": "...", "text": "..."}`.
- Numéros normalisés en E.164 (`06 12 34 56 78` → `+212612345678`).
- `SMS_PROVIDER` vide désactive l’envoi (`SmsNotConfigured`). Les logs ne
  contiennent jamais le numéro, le texte ni les secrets.
- Tests : `backend/apps/notifications/tests/test_sms.py`.

### Prérequis avant activation

Le modèle actuel ne contient encore aucun numéro de téléphone : ni sur le
compte patient, ni sous forme de contact d’urgence structuré (les contacts
sont des entrées médicales chiffrées au format libre). Il reste donc à décider
et implémenter la collecte/vérification du numéro patient et/ou des contacts
d’urgence, puis à brancher l’outbox SMS dessus. Aucun schéma n’a été inventé.

## 1 ter. Sauvegardes chiffrées et restauration

**Statut : exercice réel de sauvegarde et de restauration réussi le
20 décembre 2026 sur une base PostgreSQL 16 de test locale. Reste à refaire
l’exercice sur le serveur de production et avec le stockage S3-compatible réel.

- `manage.py backup_database` lance `pg_dump --format=custom`, chiffre le dump
  en AES-256-GCM avec `BACKUP_ENCRYPTION_KEY` (clé 32 octets en base64,
  distincte de `MASTER_KEY`) et n’écrit sur disque que le chiffré
  (`ape-backup-<horodatage>.dump.enc`, permissions 0600). Les journaux et la
  sortie ne contiennent ni dump, ni mot de passe, ni clé.
- L’envoi hors site est optionnel : dès que `BACKUP_S3_BUCKET` est défini, le
  chiffré est téléversé vers un stockage S3-compatible (boto3). Un échec
  d’envoi échoue la commande mais conserve la copie locale chiffrée.
- `BACKUP_RETENTION_DAYS` purge les fichiers locaux plus anciens ; seuls les
  noms correspondant au format attendu sont supprimés.
- `manage.py restore_database <fichier> --confirm` déchiffre en mémoire et
  alimente `pg_restore` ; sans `--confirm`, la commande refuse de s’exécuter.
- Le service Compose `backup` exécute une sauvegarde par jour dans le volume
  `backup-data`. L’image backend embarque `postgresql-client-16`, aligné sur
  PostgreSQL 16 (un client 17 émet des ordres refusés par le serveur 16 lors
  de la restauration).
- Tests : `backend/apps/backups/tests/test_backups.py` (chiffrement,
  altération, clé absente, envoi S3 simulé, purge, refus sans confirmation,
  erreurs d’écriture et échec de `pg_restore`).

### Exercice réel effectué

Contre la base PostgreSQL 16 de développement, via l’image backend de
production et un volume Docker neuf :

```text
backup: backup=ape-backup-20261220T223408Z.dump.enc bytes=106432 uploaded=false pruned=0
restore completed
restore exit: 0 in 5.29s
source tables: 28, rows: 182; restored tables: 28, rows: 182; differing tables: 0
```

L’exercice a révélé et fait corriger trois défauts : volume `/app/backups`
appartenant à `root` (image Docker), `pg_restore` sans `--dbname` sur une
entrée standard, et client PostgreSQL 17 face à un serveur 16.

### Prérequis avant pilote

- Générer `BACKUP_ENCRYPTION_KEY`, la conserver hors du serveur (coffre ou
  escrow séparé) : sans elle, aucune restauration n’est possible.
- Créer le bucket S3-compatible et ses identifiants, puis vérifier un envoi
  réel.
- Refaire l’exercice de restauration sur une base de test du serveur de
  production et mesurer le délai (objectif : moins de 4 h, perte maximale 24 h).
- Planifier une copie hors site indépendante du fournisseur d’hébergement.

## 2. Passkey sur appareil physique

**Statut : non réalisable dans l’environnement de développement actuel.**

Les parcours d’enregistrement et de connexion ont été validés avec un
authentificateur virtuel (CDP/Edge headless), mais pas encore avec un capteur
biométrique réel. Avant le pilote, exécuter cette vérification manuelle sur au
moins un Android et un iPhone :

1. Créer un compte patient fictif et enregistrer une passkey avec l’empreinte
   ou le visage de l’appareil.
2. Se déconnecter, puis se reconnecter avec la passkey et confirmer que le
   serveur ne reçoit aucun gabarit biométrique.
3. Vérifier que la connexion par mot de passe et TOTP fonctionne toujours en
   secours.
4. Vérifier que la révocation d’une passkey et la déconnexion à distance
   fonctionnent.
5. Rejouer le parcours avec un médecin désactivé : la passkey doit être refusée.

Consigner la date, le modèle d’appareil, la version du système et le résultat.

## 3. CI GitHub Actions

**Statut : workflow exécuté et vert sur GitHub Actions le 20 décembre 2026.**

Le fichier `.github/workflows/ci.yml` lance :

- backend : PostgreSQL 16, `manage.py check`, contrôle des migrations,
  `ruff check`, `ruff format --check`, `pytest`, `bandit` (moyennes et hautes),
  `pip-audit` ;
- frontend : `npm ci`, lint, tests, build PWA, `npm audit --omit=dev`.

Le dépôt étant public, les exécutions sont consultables dans l’onglet Actions
(`https://github.com/Yennou123/ape_scours/actions`). Le push initial et le push
des tâches A à E ont abouti à un run `CI` réussi.

## 4. Compte fictif de la base de développement

Le compte `fictitious-passkey-patient` et ses deux passkeys ont été supprimés de
`backend/dev.sqlite3`. Cette base est ignorée par Git et ne contient que des
données de démonstration.

## 5. Décisions hors code

Les sujets suivants restent nécessaires avant un pilote réel et ne peuvent pas
être tranchés par le code seul :

- pays de déploiement initial, hébergeur et localisation des données ;
- fournisseur SMS pour les notifications ;
- durées de conservation et procédure d’effacement ;
- processus humain de vérification des hôpitaux ;
- revue juridique et désignation d’un DPO ;
- audit de sécurité externe avant toute donnée médicale réelle.
