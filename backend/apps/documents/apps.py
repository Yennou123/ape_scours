"""Documents application: encrypted uploaded documents."""

from __future__ import annotations

from django.apps import AppConfig


class DocumentsConfig(AppConfig):
    """Configuration for the documents application."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.documents"
