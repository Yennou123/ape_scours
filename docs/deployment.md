# Déploiement de production — APE-scours

Guide opérationnel pour déployer la pile de production et activer les services
payants. **Statut : prototype avec données fictives uniquement.** Aucune donnée
médicale réelle ne doit être déployée avant l’audit de sécurité externe et la
revue juridique.

## 1. Architecture déployée

`docker-compose.prod.yml` orchestre six services :

| Service | Rôle | Exposition |
| --- | --- | --- |
| `frontend` | Caddy : PWA compilée, HTTPS automatique, proxy `/api/*` et `/admin/*` | Internet, ports 80 et 443 (TCP + UDP pour HTTP/3) |
| `backend` | Django + gunicorn ; applique les migrations et `collectstatic` au démarrage | Réseau interne uniquement |
| `notifications` | Boucle `manage.py send_notifications --limit 100` toutes les 60 s | Interne |
| `backup` | `manage.py backup_database` au démarrage puis toutes les 24 h | Interne |
| `db` | PostgreSQL 16 | Interne |
| `clamav` | Analyse antivirus des documents | Interne |

Seul Caddy est publié. PostgreSQL, ClamAV et Django ne sont jamais joignables
depuis Internet. Les volumes nommés conservent les données (`postgres-data`,
`clamav-db`, `static-data`, `caddy-data`, `caddy-config`, `backup-data`).

Caddy applique une Content-Security-Policy aux réponses statiques de la PWA
(`default-src 'self'`, scripts et service worker de même origine, styles inline
autorisés pour les attributs `style` de React, `frame-ancestors 'none'`). Les
routes `/api/*` et `/admin/*` conservent la CSP plus stricte émise par Django.
Le `Permissions-Policy` de Caddy autorise la caméra pour la PWA elle-même
(`camera=(self)`) afin de permettre le scan du QR de partage ; microphone,
géolocalisation et paiement restent interdits.

## 2. Services à acheter ou activer

À souscrire avant la mise en ligne ; les valeurs vont ensuite dans `.env`.

| Besoin | Recommandation | Notes |
| --- | --- | --- |
| Nom de domaine | Domaine `.ma` (ou `.com`/`.org` selon le pilote) | Prévoir `A`/`AAAA` vers le serveur. Le domaine expéditeur d’emails peut être un sous-domaine. |
| Serveur | VPS ou cloud au Maroc, 2 vCPU / 4 Go RAM minimum | Localisation des données à confirmer avec le juriste (voir `docs/pilot-readiness.md`). |
| Certificats TLS | Inclus (Let’s Encrypt via Caddy) | Rien à acheter ; ports 80 et 443 ouverts obligatoires. |
| Email transactionnel | Brevo, Postmark, SES ou équivalent | Fournir hôte SMTP, port, identifiants. Configurer SPF, DKIM et DMARC. |
| SMS transactionnel | Twilio, Vonage ou agrégateur marocain | Optionnel au départ. Voir la section 8 et les prérequis dans `docs/pilot-readiness.md`. |
| Stockage hors site | Bucket S3-compatible (compatible `boto3`) | Requis pour une sauvegarde hors site. |
| Supervision | Sonde HTTP externe sur `/api/health/` + alerte | Optionnel mais recommandé au pilote. |
| Antivirus | Aucun achat : image `clamav/clamav:stable` | Mises à jour de signatures automatiques. |

## 3. Prérequis serveur

- Docker Engine avec le plugin Compose (`docker compose version`).
- Les ports 80 et 443 (TCP et UDP) ouverts dans le pare-feu et chez
  l’hébergeur ; SSH restreint aux adresses d’administration.
- Le DNS du domaine pointe vers le serveur **avant** le premier démarrage de
  Caddy, pour obtenir le certificat.
- Accès à un coffre-fort ou à un escrow pour conserver les clés générées.

## 4. Configuration `.env`

Sur le serveur, à la racine du dépôt :

```bash
cp .env.prod.example .env
chmod 600 .env
```

Renseigner toutes les valeurs. Générer les secrets avec les commandes
suivantes, sans jamais les committer ni les journaliser :

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(64))"
python3 -c "import base64, secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())"
```

- `SECRET_KEY` : première commande.
- `MASTER_KEY` : deuxième commande (clé de chiffrement des données médicales).
- `BACKUP_ENCRYPTION_KEY` : deuxième commande, **tirée séparément** de
  `MASTER_KEY`, et conservée hors du serveur. Sans elle, aucune sauvegarde
  n’est restaurable.
- `POSTGRES_PASSWORD` : lettres et chiffres uniquement (inséré dans l’URL de
  connexion).
- `ALLOWED_HOSTS` : le domaine, plus `localhost,127.0.0.1`.
- `FRONTEND_BASE_URL` : `https://<domaine>`.
- `WEBAUTHN_RP_ID` : le domaine nu (sans schéma ni port).
- `WEBAUTHN_ORIGIN` : `https://<domaine>`.
- `DEFAULT_FROM_EMAIL` : adresse du domaine expéditeur.
- `EMAIL_HOST` : obligatoire en production (le démarrage échoue sinon).

**Passkeys** : le navigateur vérifie que le domaine WebAuthn (`WEBAUTHN_RP_ID`,
`WEBAUTHN_ORIGIN`) correspond au domaine réellement visité. Tester
l’enregistrement d’une passkey sur le domaine de production après le
déploiement, pas seulement sur `localhost`.

## 5. Premier déploiement

```bash
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml up -d
docker compose -f docker-compose.prod.yml ps
```

Au démarrage :

1. `db` devient sain ; `clamav` télécharge sa base de signatures (quelques
   minutes) ;
2. `backend` applique `migrate --noinput`, lance `collectstatic`, puis gunicorn ;
3. `notifications` et `backup` démarrent après `backend` sain ;
4. `frontend` obtient le certificat et sert le site en HTTPS.

Suivi des journaux :

```bash
docker compose -f docker-compose.prod.yml logs -f backend
docker compose -f docker-compose.prod.yml logs -f frontend
```

## 6. Vérifications après la mise en ligne

À exécuter systématiquement, avec des données fictives uniquement :

1. `https://<domaine>/` répond en HTTPS valide et redirige le HTTP vers HTTPS.
2. `https://<domaine>/api/health/` répond `200` ; les en-têtes HSTS, CSP
   (`default-src 'none'`), `X-Content-Type-Options` et `X-Frame-Options` sont
   présents. La page `/` porte la CSP de la PWA et aucune violation CSP
   n’apparaît dans la console du navigateur.
3. Créer un compte patient fictif, enregistrer une passkey avec le capteur d’un
   appareil réel, se reconnecter par passkey.
4. Recevoir réellement l’email de vérification (vérifier aussi la délivrabilité
   et le dossier de courrier indésirable).
5. Téléverser un PDF fictif bénin (accepté) puis le fichier de test EICAR
   (refusé) : confirme que ClamAV est joignable.
6. Accès d’urgence simulé entre un médecin fictif et un patient fictif :
   journal d’audit, notification email et tableau de bord hôpital.
   Si le SMS est activé : numéro patient vérifié par OTP, opt-in activé, puis
   SMS patient reçu ; ajouter un contact d’urgence avec alerte SMS, rejouer
   l’accès d’urgence et vérifier le SMS au contact.
7. Partage par QR sur appareils physiques : créer un partage côté patient
   fictif, scanner le QR depuis un compte médecin fictif sur Android puis
   iPhone en HTTPS. Vérifier que la caméra s’arrête après lecture, que le code
   prérempli est validé manuellement, et que la saisie manuelle reste
   disponible si `BarcodeDetector` n’est pas pris en charge ou si l’accès à la
   caméra est refusé.
8. Lancer une sauvegarde et une restauration de test (section 7).

## 7. Sauvegardes et restauration

- Le service `backup` exécute `manage.py backup_database` puis attend 86 400 s.
- Le fichier produit est chiffré AES-256-GCM ; il est écrit dans
  `/app/backups` (volume `backup-data`) et, si `BACKUP_S3_BUCKET` est défini,
  téléversé sur le stockage S3-compatible.
- `BACKUP_RETENTION_DAYS` purge les copies locales plus anciennes.

Sauvegarde manuelle et vérification :

```bash
docker compose -f docker-compose.prod.yml exec backend python manage.py backup_database
docker compose -f docker-compose.prod.yml exec backup ls -l /app/backups
```

**Exercice de restauration** (à réaliser sur une base de test, jamais sur la
production sans sauvegarde préalable). La commande refuse de s’exécuter sans
`--confirm` :

```bash
docker compose -f docker-compose.prod.yml exec backup \
  python manage.py restore_database /app/backups/<nom-du-fichier>.dump.enc --confirm
```

Consigner la date, la durée et le résultat de l’exercice. Cible : perte de
données maximale 24 h, rétablissement sous 4 h.

## 8. SMS (optionnel)

Le numéro du patient se vérifie par OTP dans l’onglet « Notifications SMS »
du tableau de bord patient ; l’opt-in SMS est désactivé par défaut. Les
contacts d’urgence structurés peuvent recevoir une alerte SMS s’ils sont
inclus dans la fiche d’urgence et que `notify_sms` est coché. Le service
`notifications` envoie les emails et les SMS en attente toutes les 60 s.

Pour activer l’envoi, renseigner `SMS_PROVIDER` et les variables associées
(`SMS_API_URL`, `SMS_ACCOUNT_SID`, `SMS_API_KEY`, `SMS_API_SECRET`,
`SMS_SENDER`), puis tester avec un numéro de recette. Détails et prérequis :
section SMS de `docs/pilot-readiness.md`.

## 9. Mise à jour

```bash
git pull --ff-only
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml up -d
```

Les migrations sont appliquées automatiquement au redémarrage du backend.
Sauvegarder avant toute mise à jour structurante.

## 10. Points à clore avant le pilote

- Confirmer pays, hébergeur, localisation des données et cadre légal.
- Configurer SPF, DKIM et DMARC pour le domaine expéditeur ; tester la
  délivrabilité vers les principales messageries.
- Si le SMS est activé : choisir le fournisseur, renseigner `SMS_PROVIDER`,
  vérifier l’expéditeur et tester un envoi réel de recette.
- Réaliser et chronométrer un exercice de restauration complet.
- Vérifier une passkey sur Android et iPhone physiques.
- Vérifier le scan caméra du QR de partage sur Android et iPhone physiques
  (HTTPS, `BarcodeDetector`, arrêt caméra et repli saisie manuelle).
- Prévoir le durcissement de l’accès à `/admin/*` (liste d’autorisation ou
  restriction réseau) selon le besoin.
- Faire réaliser l’audit de sécurité externe et la revue juridique.
