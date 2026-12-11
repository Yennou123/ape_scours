"""Hospitals application: hospitals, doctors and activation codes."""

from __future__ import annotations

from django.apps import AppConfig


class HospitalsConfig(AppConfig):
    """Configuration for the hospitals application."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.hospitals"
