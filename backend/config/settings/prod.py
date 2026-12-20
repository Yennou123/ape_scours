"""Production settings for APE-scours."""

from __future__ import annotations

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403
from .base import DATABASE_URL, DEFAULT_FROM_EMAIL, EMAIL_HOST, env_bool, env_list

DEBUG = env_bool("DEBUG", False)

ALLOWED_HOSTS = env_list("ALLOWED_HOSTS")
if not ALLOWED_HOSTS:
    raise ImproperlyConfigured("ALLOWED_HOSTS must be set in production.")

if DATABASE_URL is None:
    raise ImproperlyConfigured("DATABASE_URL must be set in production.")

# Real email delivery is mandatory in production: the console backend would
# silently drop verification links and emergency access notices.
if not EMAIL_HOST:
    raise ImproperlyConfigured("EMAIL_HOST must be set in production.")
if DEFAULT_FROM_EMAIL.endswith("@localhost"):
    raise ImproperlyConfigured("DEFAULT_FROM_EMAIL must be set in production.")

# HTTPS and transport security.
SECURE_SSL_REDIRECT = True
# Caddy terminates TLS and forwards X-Forwarded-Proto; trust it so Django
# detects HTTPS without redirecting in a loop.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 31_536_000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "no-referrer"
X_FRAME_OPTIONS = "DENY"
