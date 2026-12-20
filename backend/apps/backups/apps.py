"""App configuration for encrypted database backups."""

from __future__ import annotations

from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class BackupsConfig(AppConfig):
    """Register the backups management commands."""

    name = "apps.backups"
    verbose_name = _("Backups")
