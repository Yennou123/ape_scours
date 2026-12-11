"""Development settings for APE-scours."""

from __future__ import annotations

import os

from .base import *  # noqa: F403
from .base import BASE_DIR, env_bool, env_list

DEBUG = env_bool("DEBUG", True)

ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", ["localhost", "127.0.0.1"])

# Local convenience only: fall back to SQLite when DATABASE_URL is not set.
# Production always requires PostgreSQL (see prod.py).
if not os.environ.get("DATABASE_URL"):
    DATABASES = {  # noqa: F405
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "dev.sqlite3",
        }
    }

# Console email backend placeholder: no real email is sent in development.
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
