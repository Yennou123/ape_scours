# Cahier des charges APE-scours — Version 2

*Version 2 consolidée, novembre 2026. Document de référence pour la réalisation du projet avec OpenCode. Statut : prototype fonctionnel avec données fictives, puis pilote après audit de sécurité.*

## 1. Présentation générale

### 1.1 Nom de l’application

APE-scours

### 1.2 Objectif principal

Application web sécurisée, installable sur mobile (PWA), où chaque patient conserve son historique médical. En cas d’urgence, notamment si le patient est inconscient, un médecin habilité peut consulter une **fiche d’urgence** limitée à l’essentiel, tandis que le reste du dossier reste protégé par le patient.

### 1.3 Principe directeur : deux niveaux de données

- **Fiche d’urgence** : groupe sanguin, allergies, traitements en cours, pathologies chroniques, contacts d’urgence. Elle est accessible à un médecin habilité par le mode d’accès d’urgence (section 4.5), sans le code du patient, avec traçabilité complète.
- **Dossier complet** : antécédents détaillés, documents téléversés, notes. Il reste verrouillé par le patient et n’est accessible qu’avec son consentement (code secret ou partage temporaire).

### 1.4 Corrections apportées à la version 1

| Point de la version 1 | Problème | Correction en version 2 |
| --- | --- | --- |
| Accès par biométrie d’un patient inconscient | Avec WebAuthn, la biométrie reste sur l’appareil du patient et ne permet pas d’identifier quelqu’un côté serveur | Mode d’accès d’urgence (« bris de glace ») pour les médecins habilités, via carte d’urgence (QR) |
| Code secret du patient pour verrouiller | Un patient inconscient ne peut pas le donner | Séparation fiche d’urgence / dossier complet |
| Hôpitaux créent des médecins | Personne ne vérifie les hôpitaux | Ajout d’un rôle super-administrateur |
| Code médecin permanent | Un code durable est un risque | Code d’activation à usage unique, puis authentification forte |
| Cadre légal : RGPD uniquement | Ne s’applique que dans l’UE | Section légale adaptée au pays de déploiement |
| Multilingue en évolution future | Inadapté à des urgences | Structure multilingue dès le MVP (français, puis arabe) |

### 1.5 Périmètre et statut

- Tant qu’un audit de sécurité externe n’a pas eu lieu, **aucune donnée médicale réelle** ne doit être saisie.
- L’application ne pose aucun diagnostic et ne remplace pas un dossier médical officiel.
- Les données saisies par le patient sont **déclaratives** et peuvent être inexactes.

## 2. Objectifs du projet

- Permettre aux patients de renseigner, consulter et protéger leur historique médical.
- Donner aux médecins habilités un accès rapide et tracé à la fiche d’urgence.
- Sécuriser l’accès par authentification forte (passkey biométrique de l’appareil, mot de passe, code secret).
- Permettre aux hôpitaux de créer et révoquer des comptes médecins.
- Garantir la traçabilité de chaque accès et la transparence envers le patient.

## 3. Acteurs et rôles

| Rôle | Description | Droits principaux |
| --- | --- | --- |
| Patient | Titulaire du dossier | Gère ses données, sa fiche d’urgence, ses partages et sa carte d’urgence ; consulte son journal d’accès |
| Médecin | Compte créé par un hôpital actif | Accès d’urgence à la fiche ; accès au dossier si le patient l’autorise ; jamais de liste de patients |
| Administrateur hôpital | Responsable d’un hôpital validé | Crée, désactive les médecins ; consulte le journal d’accès de son hôpital ; **ne voit aucune donnée médicale** |
| Super-administrateur | Opérateur de la plateforme | Valide ou suspend les hôpitaux ; supervise les journaux ; traite les récupérations de compte ; **ne voit aucune donnée médicale** |

## 4. Concepts clés

### 4.1 Fiche d’urgence

Sous-ensemble du dossier choisi par le patient. Valeur par défaut : groupe sanguin, allergies, traitements en cours, pathologies chroniques, contacts d’urgence. Chaque champ peut être inclus ou exclu par le patient.

### 4.2 Dossier complet et verrou

L’accès au dossier complet par le patient lui-même exige une session authentifiée puis le code secret (ou une passkey). Le code secret est haché (Argon2) et bloque temporairement l’accès après 5 échecs.

### 4.3 Données déclarées et données validées

Chaque entrée est marquée **déclarée par le patient** ou **validée par un médecin** (avec nom du médecin, hôpital et date). L’interface affiche clairement la différence.

### 4.4 Partage consenti

Le patient génère depuis son application un code ou QR valable pour une durée limitée (15 minutes par défaut), en choisissant lecture seule ou lecture et écriture. Il peut le révoquer à tout moment.

### 4.5 Accès d’urgence (« bris de glace »)

Un médecin authentifié peut ouvrir la fiche d’urgence d’un patient sans son consentement préalable, après avoir déclaré un motif d’urgence. L’accès est limité en durée, en lecture seule, entièrement journalisé et notifié au patient.

### 4.6 Carte d’urgence

Carte (QR code + identifiant imprimé) contenant uniquement un **identifiant opaque non devinable**, jamais de donnée médicale. Le patient peut la régénérer, ce qui invalide l’ancienne.

## 5. Exigences fonctionnelles

### 5.1 Comptes et authentification (AUTH)

- **AUTH-01** Inscription patient avec email ou téléphone vérifié et mot de passe d’au moins 12 caractères, refus des mots de passe courants.
- **AUTH-02** Passkey WebAuthn (empreinte ou visage du téléphone, ou clé de sécurité) enregistrée à l’inscription. Connexion par passkey, ou mot de passe plus second facteur TOTP.
- **AUTH-03** Code secret du dossier (6 chiffres minimum), haché, avec blocage temporaire après 5 échecs.
- **AUTH-04** 10 codes de récupération à usage unique, affichés une seule fois à l’inscription.
- **AUTH-05** Récupération de compte si tous les moyens sont perdus : validation humaine par le super-administrateur, délai de sécurité de 48 h, notification sur tous les canaux connus.
- **AUTH-06** Sessions courtes (inactivité 15 min pour un patient, 10 min pour un médecin), liste des appareils connectés, déconnexion à distance.
- **AUTH-07** Médecin : code d’activation à usage unique (valable 72 h) généré par l’hôpital, puis mot de passe et second facteur (passkey ou TOTP) obligatoires.
- **AUTH-08** La reconnaissance faciale et digitale passe **uniquement** par le capteur de l’appareil (WebAuthn). Le serveur ne stocke aucun gabarit biométrique.

### 5.2 Patient (PAT)

- **PAT-01** Tableau de bord personnel.
- **PAT-02** Formulaires : identité, groupe sanguin, allergies (substance, réaction, gravité), pathologies, traitements en cours, antécédents, contacts d’urgence.
- **PAT-03** Pour chaque entrée, case « inclure dans la fiche d’urgence ».
- **PAT-04** Téléversement de documents (PDF, JPEG, PNG, 10 Mo maximum), chiffrés, exclus de la fiche d’urgence.
- **PAT-05** Modification et suppression des données, export (JSON et PDF), demande de suppression du compte.
- **PAT-06** Journal d’accès lisible : qui a consulté quoi, quand, dans quel cadre (consenti ou urgence).
- **PAT-07** Partage temporaire par code ou QR (section 4.4), avec révocation.
- **PAT-08** Génération et régénération de la carte d’urgence (QR et PDF imprimable).
- **PAT-09** Notifications (email ou SMS) à chaque accès d’urgence.

### 5.3 Médecin (MED)

- **MED-01** Connexion et tableau de bord.
- **MED-02** Accès d’urgence à la fiche (scénario 6.1).
- **MED-03** Accès au dossier par partage du patient ; ajout d’entrées marquées « validées par médecin » si l’écriture est autorisée.
- **MED-04** Aucune recherche libre de patients ni liste de patients : accès uniquement par QR, identifiant de carte ou code de partage.
- **MED-05** Consultation de l’historique de ses propres accès.

### 5.4 Hôpital (HOP)

- **HOP-01** Compte administrateur hôpital créé par le super-administrateur après vérification de l’établissement.
- **HOP-02** Création des comptes médecins et génération des codes d’activation.
- **HOP-03** Désactivation immédiate d’un médecin, avec coupure de ses sessions.
- **HOP-04** Consultation et export du journal d’accès de ses médecins.
- **HOP-05** Alerte si un médecin dépasse un seuil d’accès d’urgence (paramétrable).

### 5.5 Super-administration (ADM)

- **ADM-01** Vérification, activation et suspension des hôpitaux.
- **ADM-02** Supervision des journaux d’audit et statistiques anonymes.
- **ADM-03** Traitement des demandes de récupération de compte.

## 6. Scénarios clés

### 6.1 Urgence : patient inconscient

1. Le médecin identifie le patient par le QR de sa carte d’urgence ou par l’identifiant imprimé sur la carte.
2. Le médecin se connecte (mot de passe et passkey ou TOTP). Son compte doit appartenir à un hôpital actif.
3. L’application demande un motif d’urgence obligatoire (liste prédéfinie plus commentaire libre) et la confirmation que le patient ne peut pas donner son consentement.
4. L’entrée du journal d’audit est écrite **avant** l’affichage. Si l’écriture échoue, l’accès est refusé.
5. La fiche d’urgence s’affiche en lecture seule pendant 60 minutes maximum, avec le nom du médecin en filigrane, sans téléchargement ni documents.
6. Le patient (et ses contacts d’urgence si configuré) reçoit une notification, l’hôpital voit l’accès sur son tableau de bord.
7. Revue a posteriori : l’hôpital peut demander une justification ; un accès abusif entraîne la suspension du médecin.

### 6.2 Consultation normale avec consentement

Le patient génère un code de partage depuis son application déverrouillée, le médecin le saisit, accède au dossier pour la durée choisie, puis l’accès expire ou est révoqué.

### 6.3 Intégration d’un hôpital et d’un médecin

Le super-administrateur vérifie l’hôpital et crée son administrateur, qui crée un médecin. Le médecin reçoit un code d’activation, définit son mot de passe, enregistre sa passkey ou son TOTP, puis accède à l’application.

### 6.4 Perte du téléphone

Le patient utilise un code de récupération. Sans code, il passe par la récupération validée par le super-administrateur, avec délai de 48 h et notification.

### 6.5 Départ d’un médecin

L’administrateur hôpital désactive le compte, ses sessions sont coupées immédiatement et ses accès restent dans le journal.

## 7. Sécurité et conformité

### 7.1 Chiffrement

- HTTPS obligatoire partout, en-têtes de sécurité (HSTS, CSP).
- Données médicales sensibles chiffrées au niveau applicatif en AES-256-GCM avec une clé de données par patient (chiffrement d’enveloppe), clé maître hors du dépôt (variable d’environnement pour le prototype, service de gestion de clés pour le pilote).
- Documents chiffrés avant stockage.
- Mots de passe et codes secrets hachés avec Argon2.

### 7.2 Contrôle d’accès

- Contrôle par rôle **et** par objet : chaque requête vérifie le rôle, l’appartenance et l’autorisation (consentement, urgence active).
- Refus par défaut. Les administrateurs n’ont jamais accès aux données médicales.

### 7.3 Traçabilité

- Journal d’audit en ajout seul (aucun UPDATE ni DELETE possible pour l’utilisateur de base de données de l’application), avec chaînage de hachage pour détecter toute altération.
- Chaque accès, échec de connexion, changement de droit et action d’administration est journalisé.
- Aucune donnée médicale dans les journaux techniques.

### 7.4 Protection applicative

- Limitation de débit (connexion, codes, QR), protection CSRF, cookies HttpOnly, Secure, SameSite.
- Validation stricte des fichiers (type réel, taille), analyse antivirus recommandée au pilote.
- Dépendances auditées (pip-audit, npm audit), analyse statique (bandit, ruff).

### 7.5 Cadre légal (à confirmer avec un juriste ou DPO)

Les données de santé sont une catégorie sensible dans presque toutes les législations. Le pays de déploiement initial doit être fixé, car le cadre dépend de lui :

- **Maroc** : loi 09-08 et Commission nationale de contrôle de la protection des données personnelles (CNDP).
- **Sénégal** : loi 2008-12 et Commission de protection des données personnelles (CDP).
- **Union européenne** : RGPD (article 9 sur les données de santé).

Dans tous les cas : consentement explicite, finalité limitée, minimisation, droits d’accès, de rectification et de suppression, durée de conservation définie, localisation de l’hébergement conforme, formalités préalables auprès de l’autorité avant le pilote. L’exactitude de cette liste doit être vérifiée avant tout déploiement.

## 8. Exigences non fonctionnelles

- **Disponibilité** : objectif de 99,5 % pour le pilote, sauvegardes quotidiennes chiffrées, restauration testée (perte de données maximale 24 h, rétablissement sous 4 h).
- **Mobile** : PWA installable, écrans à partir de 360 px, usage à une main.
- **Rapidité d’urgence** : fiche d’urgence affichée en moins de 3 secondes après authentification du médecin.
- **Multilingue** : français et arabe (écriture de droite à gauche) avant le pilote, anglais ensuite ; textes jamais écrits en dur dans le code.
- **Accessibilité** : contrastes, navigation clavier, tailles de police adaptables.
- **Observabilité** : endpoint de santé, journaux structurés sans donnée médicale.
- **Qualité** : tests automatisés obligatoires sur tout code touchant l’authentification, les droits et le chiffrement.

## 9. Architecture technique

### 9.1 Stack retenue

| Couche | Choix |
| --- | --- |
| Backend | Python 3.12, Django (version LTS la plus récente), Django REST Framework |
| Base de données | PostgreSQL |
| Frontend | React, TypeScript, Vite, PWA, i18next |
| Biométrie | WebAuthn via la bibliothèque Python `webauthn` |
| Second facteur | TOTP (`pyotp`) |
| Hachage | Argon2 (`argon2-cffi`) |
| Chiffrement | `cryptography` (AES-256-GCM) |
| Conteneurs | Docker Compose |
| Qualité | pytest, ruff, bandit, pip-audit, GitHub Actions |
| Tâches asynchrones | Celery et Redis, à partir de la phase notifications |

Pourquoi pas MongoDB : les droits d’accès par rôle et les relations patients, médecins et hôpitaux sont relationnels. Pourquoi pas Rust : projet de type CRUD sécurisé, où Django fournit déjà authentification, permissions et administration éprouvées.

### 9.2 Structure du dépôt

```
ape-scours/
  AGENTS.md
  docker-compose.yml
  backend/        (config/, apps/accounts, patients, hospitals, access, audit, documents)
  frontend/
  docs/
```

### 9.3 Modèle de données principal

User (rôle), WebAuthnCredential, RecoveryCode, PatientProfile, EmergencyCard (jeton opaque), MedicalEntry (type, contenu chiffré, statut déclaré ou validé, inclus dans la fiche d’urgence), Document, Hospital, DoctorProfile, ActivationCode, ShareGrant (partage consenti), EmergencyAccess (médecin, patient, motif, début, fin), AuditLog (chaîné).

## 10. Feuille de route

Durées indicatives pour un prototype développé avec assistance IA. La version 1 prévoyait 6 semaines de MVP, ce qui est irréaliste avec la biométrie, la sécurité et la conformité.

| Phase | Contenu | Durée | Critère de sortie |
| --- | --- | --- | --- |
| P0 | Cadrage, squelette du projet, AGENTS.md, CI | 1 semaine | Le projet démarre, les tests de base passent |
| P1 | Comptes, rôles, journal d’audit chaîné | 1 à 2 semaines | Droits testés pour chaque rôle |
| P2 | Profil patient, fiche d’urgence, chiffrement | 2 semaines | Données chiffrées en base, tests de droits |
| P3 | Hôpitaux et médecins, codes d’activation, révocation | 1 à 2 semaines | Cycle complet création, activation, désactivation |
| P4 | Partage consenti et accès d’urgence | 2 semaines | Scénarios 6.1 et 6.2 passent de bout en bout |
| P5 | WebAuthn, TOTP, codes de récupération | 2 semaines | Connexion par passkey fonctionnelle |
| P6 | Documents, multilingue FR et AR, PWA | 2 semaines | Mobile utilisable, arabe en RTL |
| P7 | Durcissement, tests, audit interne | 2 semaines | Aucune alerte haute, couverture des modules sensibles |
| P8 | Audit externe, volet juridique, pilote (hors prototype) | 4 semaines ou plus | Autorisations obtenues, audit validé |

Définition de terminé pour chaque phase : tests verts, ruff et bandit sans alerte haute, revue du code, commit dédié.

## 11. Évolutions futures

- Intégration avec les systèmes hospitaliers existants.
- Application mobile native.
- Notifications automatiques avancées.
- Accès élargi optionnel au dossier complet en urgence, décidé par le patient.
- Assistant médical IA, uniquement après la maturité sécurité et réglementaire.

## 12. Risques et décisions ouvertes

### 12.1 Risques

- Faux médecins ou faux hôpitaux : validation obligatoire par le super-administrateur.
- Accès d’urgence abusifs : journal chaîné, alertes, notification au patient, suspension.
- Perte d’accès du patient : codes de récupération et procédure validée.
- Données inexactes : distinction déclarées et validées.
- Failles dans le code généré par IA : tests, analyse statique, revue, audit externe avant toute donnée réelle.
- Conformité légale : consultation d’un juriste avant le pilote.

### 12.2 Décisions ouvertes

- Pays de déploiement initial et hébergeur (localisation des données).
- Qui vérifie les hôpitaux et selon quel processus.
- Accès élargi au dossier complet en urgence (désactivé par défaut).
- Fournisseur SMS pour les notifications.
- Langues supplémentaires après le français et l’arabe.
