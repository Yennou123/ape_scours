"""Access application: consented shares and emergency access."""

from __future__ import annotations

from django.apps import AppConfig


class AccessConfig(AppConfig):
    """Configuration for the access application."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.access"
