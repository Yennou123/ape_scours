# Préparation du pilote — points ouverts

Mise à jour : 25 décembre 2026.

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

**Statut : collecte, vérification, outbox email/SMS et alertes aux contacts
d’urgence implémentées et testées ; envoi désactivé par défaut tant que
`SMS_PROVIDER` est vide.**

- Client : `backend/apps/notifications/sms.py`, bibliothèque standard uniquement.
- Fournisseurs configurables par `SMS_PROVIDER` :
  - `twilio` : `SMS_ACCOUNT_SID`, `SMS_API_KEY` (auth token), `SMS_SENDER` ;
  - `vonage` : `SMS_API_KEY`, `SMS_API_SECRET`, `SMS_SENDER` ;
  - `generic` : agrégateur marocain exposant une API JSON — `SMS_API_URL`
    (HTTPS obligatoire), `SMS_API_KEY` (jeton Bearer), `SMS_SENDER`. Corps
    envoyé : `{"to": "+212...", "sender": "...", "text": "..."}`.
- Numéros normalisés en E.164 (`06 12 34 56 78` → `+212612345678`).
- `SMS_PROVIDER` vide désactive l’envoi (`SmsNotConfigured`) ; côté patient,
  `POST /api/patient/phone/request-code/` répond alors 503 générique. Les logs
  ne contiennent jamais le numéro, le texte ni les secrets.
- Tests : `backend/apps/notifications/tests/test_sms.py`.

### Numéro du patient

- `PatientProfile` stocke le numéro chiffré AES-256-GCM avec la clé de données
  du patient (AAD dédiée), la date de vérification et l’opt-in SMS.
- Vérification par code OTP à 6 chiffres, valable 10 minutes, 5 essais maximum,
  renvoi limité (throttles `phone_otp_request` et `phone_otp_verify`), code
  haché Argon2 et challenge en base.
- `GET /api/patient/phone/` renvoie un statut masqué (jamais le numéro complet) ;
  `POST /api/patient/phone/request-code/` et `POST /api/patient/phone/verify/`
  gèrent la vérification ; `POST /api/patient/phone/notifications/` active ou
  désactive l’opt-in, désactivé par défaut. Un changement de numéro coupe
  l’opt-in existant.
- Tests : `backend/apps/patients/tests/test_phone.py` et `test_phone_api.py`.

### Outbox et contacts d’urgence

- `Notification` porte un canal `email` ou `sms`. `manage.py send_notifications`
  route chaque notice vers SMTP ou vers le transport SMS, avec 5 tentatives
  maximum par notice ; `no_address` et `transport_error` sont les seules
  erreurs stockées, sans adresse ni détail fournisseur.
- Un accès d’urgence crée toujours l’email au patient. Il crée en plus :
  - un SMS au patient si son numéro est vérifié **et** l’opt-in actif ;
  - un SMS à chaque contact d’urgence structuré inclus dans la fiche d’urgence
    dont le champ `notify_sms` vaut `true`.
- Les contacts d’urgence sont des entrées chiffrées `emergency_contact` au
  format fixe `{name, phone, relationship, notify_sms}` (téléphone en E.164).
  Les anciennes entrées au format libre restent lisibles mais ne déclenchent
  jamais de SMS.
- L’opt-in est relu au moment de l’envoi : un contact ou un patient qui retire
  son accord avant l’envoi ne reçoit rien. Le contexte de notification ne
  contient que l’hôpital, le code de motif et l’horodatage, jamais de donnée
  médicale, de nom de contact ni de numéro.
- Tests : `backend/apps/patients/tests/test_contacts.py` et
  `backend/apps/notifications/tests/test_notifications.py`.

### Prérequis avant activation

- Choisir le fournisseur SMS et renseigner `SMS_PROVIDER` et ses variables.
- Vérifier l’expéditeur (`SMS_SENDER`) auprès de l’opérateur et tester un envoi
  réel vers un numéro de recette fictif.
- Vérifier la file `notifications` en production : elle exécute
  `send_notifications` toutes les 60 s ; sans elle, emails et SMS restent en
  attente.
- Faire valider le texte des SMS (français et arabe) et le coût par message
  (corps borné à 480 caractères).

### Langue des notifications backend

- Chaque compte porte une langue `fr` ou `ar` (défaut `fr`), exposée et
  modifiable via `PATCH /api/auth/me/`. Le sélecteur de langue du frontend la
  met à jour et applique la langue enregistrée à la connexion.
- Les emails d’activation, de récupération de compte, de décision de
  suppression, les SMS d’accès d’urgence et les alertes aux contacts
  d’urgence sont rendus dans la langue du destinataire (celle du patient pour
  un contact), avec repli en français.
- Les étapes de récupération de compte (demande, décision, réinitialisation)
  envoient aussi un SMS au numéro vérifié du patient, même si l’opt-in des
  alertes d’urgence est désactivé. Le SMS ne contient jamais le lien, le jeton
  ni le numéro ; un échec du fournisseur n’interrompt pas la récupération.
- Les messages d’erreur de l’API suivent la même langue : celle du compte pour
  une requête authentifiée, sinon l’en-tête `Accept-Language` envoyé par le
  frontend (`fr` ou `ar`, avec repli en français). Les messages intégrés de
  Django et DRF utilisent leurs catalogues français et arabes.
- Les catalogues sont dans `backend/locale/fr` et `backend/locale/ar`
  (`.po` et `.mo` commités). `backend/scripts/compile_messages.py` les compile
  sans dépendre de GNU gettext ; l’image Docker et la CI l’exécutent.
- L’export PDF du dossier patient est rendu dans la langue du compte (`fr`
  ou `ar`). En arabe, le texte est façonné et ordonné de droite à gauche
  (`arabic-reshaper` et `python-bidi`) avec la police Amiri embarquée dans
  `backend/assets/fonts` (licence OFL) ; les tableaux sont inversés.
- La carte d’urgence est téléchargeable en PDF localisé
  (`GET /api/patient/emergency-card/pdf/`, PAT-08) : QR code vectoriel
  (`reportlab.graphics.barcode.qr`, sans dépendance supplémentaire) et
  identifiant opaque uniquement, sans aucune donnée médicale. L’audit
  `patient.card.pdf` précède la génération ; régénérer la carte invalide
  l’ancien PDF.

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

## 1 quater. Journal d’audit en ajout seul

**Statut : gardes du modèle et trigger PostgreSQL actifs.**

- Les méthodes `save()` et `delete()` de `AuditLog` refusent toute
  modification ou suppression.
- La migration `audit.0002_append_only_trigger` installe sur PostgreSQL un
  trigger `BEFORE UPDATE OR DELETE` qui rejette aussi les écritures massives
  (`QuerySet.update()`, `QuerySet.delete()`) et le SQL brut. La chaîne reste
  vérifiable par `verify_chain()` et par l’endpoint super-administrateur.
- Le repli SQLite de développement ne reçoit pas ce trigger : les gardes du
  modèle s’y appliquent seules.
- Prérequis avant pilote : déployer l’API avec un rôle PostgreSQL dédié, non
  superutilisateur et non propriétaire des tables (les migrations gardent un
  rôle à part), afin que le compte applicatif ne puisse ni désactiver le
  trigger ni modifier le schéma.

## 1 quinquies. Partage par QR code (PAT-07)

- Le patient voit un QR code du code de partage temporaire à la création
  (`SharesTab.tsx`, généré localement par la bibliothèque `qrcode` déjà
  utilisée pour la carte d’urgence). Le QR contient le code brut, jamais une
  URL ; il est remplacé à la création suivante et le code n’est jamais
  persisté côté client.
- Le médecin peut scanner ce QR depuis l’écran de partage
  (`QrScanner.tsx`) : la lecture utilise l’API native `BarcodeDetector` et la
  caméra (`getUserMedia`), puis arrête immédiatement la caméra et préremplit
  le champ code, que le médecin valide lui-même. En cas d’API absente, de
  caméra indisponible ou d’accès refusé, la saisie manuelle du code reste
  disponible avec un message localisé.
- La caméra exige HTTPS (ou localhost, contexte sécurisé) et un navigateur
  prenant en charge `BarcodeDetector` (Chromium/Android notamment). Le
  `Permissions-Policy` de Caddy autorise explicitement `camera=(self)` pour la
  PWA ; microphone, géolocalisation et paiement restent bloqués.
- À vérifier sur appareils physiques avant le pilote (procédure dans
  `docs/deployment.md`) ; aucun test réel de caméra n’a été effectué dans
  l’environnement de développement.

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
des tâches A à E ont abouti à un run `CI` réussi. Sur le commit `2a2f3d8`
(25 décembre 2026), le job frontend est vert et le job backend échoue
uniquement à l’étape « Security scans » à cause de l’alerte `pillow` ci-dessous
(toutes les autres étapes backend sont vertes, y compris PostgreSQL et
`pytest`).

## 3 bis. Couverture des modules sensibles

La couverture est mesurée avec `pytest-cov` (dépendance de test uniquement),
lignes et branches, sur `accounts`, `access`, `audit` et le chiffrement
(`apps/patients/crypto.py` et `apps/documents/services.py`). Les tests et
migrations sont exclus du calcul ; `backend/.coveragerc` fixe le plancher global
à 85 % et `backend/scripts/check_coverage.py` vérifie le seuil de 85 % pour
chaque périmètre séparément. La CI exécute `pytest --cov` puis ce script.

Relevé du 25 décembre 2026 (base SQLite de test locale, 663 tests) :
accounts 94,86 %, access 98,51 %, audit 97,83 %, chiffrement 93,02 % ;
total des périmètres 95,67 %. Aucun test supplémentaire n’a été nécessaire
pour atteindre l’objectif.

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

## 6. Alerte de dépendance en cours

Au 25 décembre 2026, `pip-audit` signale `CVE-2026-137940`
(`GHSA-rr9w-vmjp-9cg9`) dans `pillow 13.0.0`, dépendance transitive de
`reportlab`. Le correctif amont n’est pas encore publié : `13.0.0` reste la
dernière version disponible sur PyPI, et `reportlab 5.2.0` exige toujours
`pillow>=13.0.0`.

- La vulnérabilité ne se déclenche que si l’application exécute une division
  ou un modulo `ImageMath` avec `-1` sur une image TIFF non fiable en mode `I`
  (`INT32_MIN / -1` ou `% -1`). L’application n’importe pas `pillow`
  directement, n’appelle pas `ImageMath` et ne décode aucune image non fiable
  avec Pillow : la génération PDF passe par `reportlab` pour du texte et des QR
  codes vectoriels. Vérifié par génération PDF : `PIL.ImageMath` n’est pas
  chargé.
- À surveiller : mettre à jour `pillow` dès qu’une version corrigée sort et
  relancer `pip-audit` avant le pilote. Le contrôle reste actif dans la CI ;
  il n’est pas désactivé par une exception.
- Ne pas ajouter de nouvelle dépendance ni de nouveau usage d’images non
  fiables en attendant.
