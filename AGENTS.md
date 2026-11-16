# AGENTS.md — APE-scours

Ce fichier est lu au début de chaque session. Respecte-le strictement.

## 1. Contexte du projet

APE-scours est une application web sécurisée de dossier médical personnel.
Le patient garde son historique médical. En cas d'urgence (patient inconscient),
un médecin habilité peut ouvrir une **fiche d'urgence** limitée à l'essentiel.
Le reste du dossier reste verrouillé par le patient.

Acteurs : patient, médecin, administrateur d'hôpital, super-administrateur.
Le cahier des charges de référence est `docs/cahier-des-charges-v2.md` (s'il existe).
En cas de doute sur une règle métier, **pose la question, ne devine pas**.

**Statut : prototype. Uniquement des données fictives. Aucune donnée réelle.**

## 2. Stack

- Backend : Python 3.12, Django (LTS), Django REST Framework
- Base de données : PostgreSQL (configuration via variable `DATABASE_URL`)
- Frontend : React, TypeScript, Vite, PWA, i18next
- Biométrie : WebAuthn avec la bibliothèque Python `webauthn`
- Second facteur : TOTP avec `pyotp`
- Hachage : `argon2-cffi`
- Chiffrement : `cryptography` (AES-256-GCM)
- Qualité : pytest, ruff, bandit, pip-audit
- Conteneurs : Docker Compose

N'ajoute **aucune dépendance** sans me la proposer d'abord, avec la raison.

## 2 bis. Structure du dépôt

```
ape-scours/
  AGENTS.md
  docker-compose.yml
  backend/
    manage.py
    config/            (settings/base.py, dev.py, prod.py)
    apps/
      accounts/        utilisateurs, rôles, authentification
      patients/        profil patient, fiche d'urgence, entrées médicales
      hospitals/       hôpitaux, médecins, codes d'activation
      access/          partages consentis, accès d'urgence
      audit/           journal d'audit chaîné
      documents/       documents chiffrés
  frontend/
  docs/
```

## 3. Commandes

Backend (depuis `backend/`) :
- Installer : `pip install -r requirements.txt`
- Migrations : `python manage.py makemigrations` puis `python manage.py migrate`
- Lancer : `python manage.py runserver`
- Tests : `pytest`
- Lint et format : `ruff check .` et `ruff format .`
- Sécurité : `bandit -r apps` et `pip-audit`

Frontend (depuis `frontend/`) :
- `npm install`, `npm run dev`, `npm run build`, `npm test`, `npm run lint`

Infrastructure : `docker compose up -d` (PostgreSQL et services).

## 4. Méthode de travail

1. Une tâche à la fois, la plus petite possible. Ne fais que ce qui est demandé.
2. Avant de coder une tâche non triviale, **annonce ton plan en quelques lignes** et attends ma validation.
3. Après chaque modification : lance `ruff check .` et `pytest`, corrige, puis **colle-moi le résultat réel** des commandes. N'affirme jamais que « ça marche » sans l'avoir exécuté.
4. Ne modifie pas des fichiers hors du sujet de la tâche. Pas de refactoring non demandé.
5. Si quelque chose est ambigu ou impossible, dis-le clairement au lieu d'inventer.
6. Ne casse jamais les tests existants. Si un test doit changer, explique pourquoi.
7. Termine chaque tâche par : liste des fichiers créés ou modifiés, commandes exécutées avec leur sortie, points non résolus.
8. Un commit par tâche validée, message au format `type(portée): résumé` (ex. `feat(accounts): add custom user model`).

## 5. Règles de sécurité (non négociables)

- Aucun secret (clé, mot de passe, jeton) dans le code ni dans git. Tout passe par variables d'environnement ; fournir un `.env.example` sans valeurs réelles.
- **Refus par défaut** : chaque vue vérifie l'authentification, le rôle **et** l'autorisation sur l'objet demandé. Jamais de route sans permission explicite.
- Les administrateurs (hôpital, super-admin) n'ont **jamais** accès aux données médicales.
- Les données médicales sensibles sont chiffrées en AES-256-GCM avant stockage (clé par patient). Ne les écris **jamais** en clair en base, dans les journaux, dans les erreurs ni dans les réponses d'API non nécessaires.
- Mots de passe et codes secrets : hachés avec Argon2, jamais stockés ni journalisés en clair.
- Pas de requêtes SQL construites par concaténation. Utilise l'ORM ou des requêtes paramétrées.
- Aucun gabarit biométrique n'est stocké ni traité côté serveur : la biométrie passe uniquement par WebAuthn sur l'appareil.
- Le journal d'audit est en **ajout seul** et chaîné par hachage. L'écriture du journal précède l'affichage d'une donnée sensible : si elle échoue, l'accès est refusé.
- Limitation de débit sur la connexion, les codes d'activation, les codes de partage et les QR.
- Cookies de session `HttpOnly`, `Secure`, `SameSite`. Protection CSRF active.
- Validation stricte de toutes les entrées, y compris les fichiers (type réel, taille).
- Messages d'erreur génériques côté utilisateur, détail uniquement dans les journaux techniques (sans donnée médicale).

## 6. Conventions de code

- Python : typage des fonctions publiques, docstrings courtes, fonctions petites, formatage `ruff`.
- Noms de code, variables, tables et commits en **anglais**.
- Textes visibles par l'utilisateur : **jamais en dur**. Utiliser le système d'internationalisation (français d'abord, arabe en RTL ensuite).
- Logique métier dans des services ou modèles, pas dans les vues.
- Un fichier de tests par module, nommés `test_*.py`.

## 7. Tests

- Tout code qui touche l'authentification, les droits, le chiffrement ou l'audit **doit** avoir des tests : cas nominal, cas refusé, cas limite.
- Tester explicitement qu'un rôle non autorisé reçoit un refus (403 ou 404).
- Objectif : au moins 85 % de couverture sur `accounts`, `access`, `audit` et le chiffrement.

## 8. Ce que tu ne dois jamais faire

- Ne contourne pas une règle de sécurité « pour aller plus vite » ou « pour le prototype ».
- N'invente pas de données médicales réalistes ; utilise des données manifestement fictives.
- Ne désactive pas un test, un linter ou une vérification pour faire passer le build.
- N'exécute pas de commande destructrice (suppression de base, `git reset --hard`, `rm -rf`) sans mon accord explicite.
- Ne pousse pas de code vers un dépôt distant sans me le demander.

## 9. Définition de « terminé »

Une tâche est terminée seulement si : le code fonctionne, `pytest` est vert, `ruff check .` et `bandit -r apps` n'ont aucune alerte haute, les règles de la section 5 sont respectées et le résumé de la section 4.7 est fourni.
