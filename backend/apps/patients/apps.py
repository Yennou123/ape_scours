"""Patients application: patient profile, emergency card, medical entries."""

from __future__ import annotations

from django.apps import AppConfig


class PatientsConfig(AppConfig):
    """Configuration for the patients application."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.patients"
