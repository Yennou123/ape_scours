"""Base Django settings for APE-scours.

Every environment-dependent value comes from an environment variable
(see ``.env.example``). No secret is ever hardcoded here.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import unquote, urlparse

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

# backend/config/settings/base.py -> backend/
BASE_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BASE_DIR.parent

load_dotenv(REPO_ROOT / ".env")


def env(name: str, default: str | None = None) -> str | None:
    """Return an environment variable, or ``default`` when unset or empty."""
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value


def env_bool(name: str, default: bool = False) -> bool:
    """Return an environment variable parsed as a boolean flag."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: Sequence[str] = ()) -> list[str]:
    """Return a comma-separated environment variable as a list."""
    raw = env(name)
    if raw is None:
        return list(default)
    return [item.strip() for item in raw.split(",") if item.strip()]


def database_config_from_url(url: str) -> dict[str, object]:
    """Build a Django DATABASES entry from a ``DATABASE_URL`` value."""
    parsed = urlparse(url)
    if parsed.scheme in {"postgres", "postgresql"}:
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": parsed.path.lstrip("/"),
            "USER": unquote(parsed.username or ""),
            "PASSWORD": unquote(parsed.password or ""),
            "HOST": parsed.hostname or "",
            "PORT": str(parsed.port or ""),
            "CONN_MAX_AGE": 60,
        }
    if parsed.scheme == "sqlite":
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": parsed.path.lstrip("/") or "db.sqlite3",
        }
    raise ImproperlyConfigured(f"Unsupported DATABASE_URL scheme: {parsed.scheme!r}")


SECRET_KEY = env("SECRET_KEY")
if SECRET_KEY is None:
    raise ImproperlyConfigured(
        "The SECRET_KEY environment variable is required. Copy .env.example to .env "
        "and set a random value."
    )

# Base64-encoded 32-byte key encapsulating every patient data key.
MASTER_KEY = env("MASTER_KEY")
if MASTER_KEY is None:
    raise ImproperlyConfigured(
        "The MASTER_KEY environment variable is required. Generate it with: "
        'python -c "import base64, secrets; '
        'print(base64.b64encode(secrets.token_bytes(32)).decode())"'
    )

DEBUG = env_bool("DEBUG", False)

ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", ["localhost", "127.0.0.1"])

DATABASE_URL = env("DATABASE_URL")
if DATABASE_URL is not None:
    DATABASES = {"default": database_config_from_url(DATABASE_URL)}

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "apps.accounts",
    "apps.patients",
    "apps.hospitals",
    "apps.access",
    "apps.notifications",
    "apps.audit",
    "apps.backups",
    "apps.documents",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.accounts.middleware.DeviceSessionMiddleware",
    "apps.accounts.middleware.AccountLanguageMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "config.middleware.SecurityHeadersMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Argon2 first: every password and secret code is hashed with Argon2.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]

# Deny by default: every DRF view must opt in explicitly.
REST_FRAMEWORK = {
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_THROTTLE_RATES": {
        # One-time activation codes are the only secret: keep guessing costly.
        "activation": "5/min",
        # Share codes are short-lived secrets too.
        "share_redeem": "10/min",
        "emergency_access": "10/min",
        # Second factors and the file secret code.
        "totp_verify": "5/min",
        "recovery_code": "5/min",
        "secret_code": "5/min",
        # Password login: keep online guessing costly.
        "login": "5/min",
        # Passkey assertions: same idea, slightly higher for retries.
        "passkey": "10/min",
        "passkey_options": "20/min",
        # Patient self-registration and email verification.
        "register": "5/hour",
        "verify_email": "10/min",
        "resend_verification": "5/hour",
        # Lost-everything account recovery.
        "recovery_request": "3/hour",
        "recovery_complete": "5/min",
        # Encrypted document uploads.
        "document_upload": "20/hour",
        # Patient account deletion requests.
        "deletion_request": "5/hour",
        # Patient record export.
        "patient_export": "10/hour",
        # Patient phone verification by SMS one-time code.
        "phone_otp_request": "5/hour",
        "phone_otp_verify": "5/min",
    },
}

LANGUAGE_CODE = "fr-fr"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

#: Project-wide message catalogs (notifications, OTP SMS, account emails).
LOCALE_PATHS = [BASE_DIR / "locale"]

# Session cookies are never readable from JavaScript. ``Secure`` is forced
# in production (see prod.py). The idle lifetime is set per role at login
# (15 min for a patient, 10 min otherwise) and slides on each request.
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 15 * 60
SESSION_SAVE_EVERY_REQUEST = True

# WebAuthn relying party. The origin must match the page that calls the
# ceremony: a mismatch makes every browser assertion fail.
WEBAUTHN_RP_ID = env("WEBAUTHN_RP_ID", "localhost")
WEBAUTHN_RP_NAME = env("WEBAUTHN_RP_NAME", "APE-scours")
WEBAUTHN_ORIGIN = env("WEBAUTHN_ORIGIN", "http://localhost:5173")

# Optional ClamAV daemon used to scan document uploads before encryption.
# An empty host disables scanning in development; a configured but unreachable
# daemon makes uploads fail closed.
CLAMAV_HOST = env("CLAMAV_HOST", "")
CLAMAV_PORT = int(env("CLAMAV_PORT", "3310"))
CLAMAV_TIMEOUT = float(env("CLAMAV_TIMEOUT", "10"))

# Public origin of the single-page app, used to build verification links.
FRONTEND_BASE_URL = env("FRONTEND_BASE_URL", "http://localhost:5173")

# Transactional email (verification links, emergency notices, recovery).
# Development prints messages to the console while EMAIL_HOST is empty.
# Setting EMAIL_HOST switches to SMTP (Brevo, Postmark, SES, etc.);
# EMAIL_BACKEND can still force another transport explicitly.
EMAIL_HOST = env("EMAIL_HOST", "")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)
EMAIL_TIMEOUT = int(env("EMAIL_TIMEOUT", "10"))
_default_email_backend = (
    "django.core.mail.backends.smtp.EmailBackend"
    if EMAIL_HOST
    else "django.core.mail.backends.console.EmailBackend"
)
EMAIL_BACKEND = env("EMAIL_BACKEND", _default_email_backend)
if EMAIL_USE_TLS and EMAIL_USE_SSL:
    raise ImproperlyConfigured("EMAIL_USE_TLS and EMAIL_USE_SSL are mutually exclusive.")
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "no-reply@localhost")

# Optional SMS delivery (PAT-09 emergency notices). An empty SMS_PROVIDER
# disables outbound SMS. Supported providers: twilio, vonage, generic (any
# Moroccan aggregator exposing a JSON HTTP endpoint with a bearer token).
SMS_PROVIDER = (env("SMS_PROVIDER", "") or "").strip().lower()
SMS_API_URL = env("SMS_API_URL", "")
SMS_ACCOUNT_SID = env("SMS_ACCOUNT_SID", "")
SMS_API_KEY = env("SMS_API_KEY", "")
SMS_API_SECRET = env("SMS_API_SECRET", "")
SMS_SENDER = env("SMS_SENDER", "")
SMS_TIMEOUT = float(env("SMS_TIMEOUT", "10"))

# Encrypted PostgreSQL backups (AES-256-GCM with a dedicated backup key).
# BACKUP_ENCRYPTION_KEY is required to run ``manage.py backup_database``.
# Offsite upload to an S3-compatible bucket is enabled when the bucket is set.
BACKUP_DIR = Path(env("BACKUP_DIR", str(BASE_DIR / "backups")))
BACKUP_ENCRYPTION_KEY = env("BACKUP_ENCRYPTION_KEY", "")
BACKUP_RETENTION_DAYS = int(env("BACKUP_RETENTION_DAYS", "7"))
BACKUP_S3_ENDPOINT_URL = env("BACKUP_S3_ENDPOINT_URL", "")
BACKUP_S3_BUCKET = env("BACKUP_S3_BUCKET", "")
BACKUP_S3_PREFIX = env("BACKUP_S3_PREFIX", "ape-scours/backups")
BACKUP_S3_REGION = env("BACKUP_S3_REGION", "us-east-1")
BACKUP_S3_ACCESS_KEY = env("BACKUP_S3_ACCESS_KEY", "")
BACKUP_S3_SECRET_KEY = env("BACKUP_S3_SECRET_KEY", "")

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
