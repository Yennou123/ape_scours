"""Tests for environment-driven SMTP email settings."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]

SMTP_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
CONSOLE_BACKEND = "django.core.mail.backends.console.EmailBackend"

PROD_ENV = {
    "SECRET_KEY": "fictitious-production-secret-key-for-tests",
    "MASTER_KEY": "bW1tbW1tbW1tbW1tbW1tbW1tbW1tbW1tbW1tbW1tbW0=",
    "ALLOWED_HOSTS": "example.test",
    "DATABASE_URL": "postgresql://user:pass@localhost:5432/ape_scours",
    "EMAIL_HOST": "smtp-relay.brevo.com",
    "DEFAULT_FROM_EMAIL": "no-reply@ape-scours.test",
}

EMAIL_KEYS = (
    "EMAIL_HOST",
    "EMAIL_PORT",
    "EMAIL_HOST_USER",
    "EMAIL_HOST_PASSWORD",
    "EMAIL_USE_TLS",
    "EMAIL_USE_SSL",
    "EMAIL_TIMEOUT",
    "EMAIL_BACKEND",
    "DEFAULT_FROM_EMAIL",
)


def run_settings(module: str, overrides: dict[str, str]) -> subprocess.CompletedProcess:
    """Import a settings module in a clean subprocess and return the result."""
    env = os.environ.copy()
    for key in EMAIL_KEYS:
        env.pop(key, None)
    env.update(overrides)
    code = (
        "import json\n"
        f"from config.settings import {module} as s\n"
        "print(json.dumps({\n"
        "  'backend': s.EMAIL_BACKEND,\n"
        "  'host': s.EMAIL_HOST,\n"
        "  'port': s.EMAIL_PORT,\n"
        "  'user': s.EMAIL_HOST_USER,\n"
        "  'tls': s.EMAIL_USE_TLS,\n"
        "  'ssl': s.EMAIL_USE_SSL,\n"
        "  'timeout': s.EMAIL_TIMEOUT,\n"
        "  'from': s.DEFAULT_FROM_EMAIL,\n"
        "}))"
    )
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_development_without_host_uses_console_backend() -> None:
    """No EMAIL_HOST keeps development mail in the console."""
    result = run_settings("dev", {"DEFAULT_FROM_EMAIL": "no-reply@example.test"})

    assert result.returncode == 0, result.stderr
    values = json.loads(result.stdout)
    assert values["backend"] == CONSOLE_BACKEND
    assert values["port"] == 587
    assert values["tls"] is True
    assert values["ssl"] is False


def test_smtp_host_enables_the_smtp_backend() -> None:
    """Setting EMAIL_HOST selects SMTP and exposes every transport setting."""
    result = run_settings(
        "dev",
        {
            "EMAIL_HOST": "smtp-relay.brevo.com",
            "EMAIL_PORT": "587",
            "EMAIL_HOST_USER": "fictitious-user",
            "EMAIL_HOST_PASSWORD": "fictitious-password",
            "EMAIL_USE_TLS": "True",
            "EMAIL_USE_SSL": "False",
            "EMAIL_TIMEOUT": "15",
            "DEFAULT_FROM_EMAIL": "no-reply@example.test",
        },
    )

    assert result.returncode == 0, result.stderr
    values = json.loads(result.stdout)
    assert values["backend"] == SMTP_BACKEND
    assert values["host"] == "smtp-relay.brevo.com"
    assert values["port"] == 587
    assert values["user"] == "fictitious-user"
    assert values["tls"] is True
    assert values["ssl"] is False
    assert values["timeout"] == 15


def test_explicit_email_backend_overrides_host_detection() -> None:
    """An explicit EMAIL_BACKEND still wins over the presence of EMAIL_HOST."""
    result = run_settings(
        "dev",
        {
            "EMAIL_HOST": "smtp-relay.brevo.com",
            "EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
            "DEFAULT_FROM_EMAIL": "no-reply@example.test",
        },
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["backend"].endswith("locmem.EmailBackend")


def test_tls_and_ssl_are_mutually_exclusive() -> None:
    """Enabling both TLS modes is refused instead of silently misbehaving."""
    result = run_settings(
        "dev",
        {
            "EMAIL_HOST": "smtp-relay.brevo.com",
            "EMAIL_USE_TLS": "True",
            "EMAIL_USE_SSL": "True",
            "DEFAULT_FROM_EMAIL": "no-reply@example.test",
        },
    )

    assert result.returncode != 0
    assert "mutually exclusive" in result.stderr


def test_production_requires_an_email_host() -> None:
    """Production refuses to start without a real mail transport."""
    env = dict(PROD_ENV)
    env["EMAIL_HOST"] = ""
    result = run_settings("prod", env)

    assert result.returncode != 0
    assert "EMAIL_HOST must be set in production" in result.stderr


def test_production_requires_a_non_local_sender() -> None:
    """Production refuses the default localhost sender address."""
    env = dict(PROD_ENV)
    env["DEFAULT_FROM_EMAIL"] = "no-reply@localhost"
    result = run_settings("prod", env)

    assert result.returncode != 0
    assert "DEFAULT_FROM_EMAIL must be set in production" in result.stderr


def test_production_accepts_a_complete_smtp_configuration() -> None:
    """A complete SMTP environment imports cleanly in production."""
    result = run_settings("prod", PROD_ENV)

    assert result.returncode == 0, result.stderr
    values = json.loads(result.stdout)
    assert values["backend"] == SMTP_BACKEND
    assert values["host"] == "smtp-relay.brevo.com"
    assert values["from"] == "no-reply@ape-scours.test"
