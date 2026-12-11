"""Custom user model with role-based access control."""

from __future__ import annotations

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils.translation import gettext_lazy as _


class User(AbstractUser):
    """Application user. The role drives every access decision."""

    class Role(models.TextChoices):
        """Roles allowed on the platform."""

        PATIENT = "patient", _("Patient")
        DOCTOR = "doctor", _("Doctor")
        HOSPITAL_ADMIN = "hospital_admin", _("Hospital administrator")
        SUPER_ADMIN = "super_admin", _("Super administrator")

    role = models.CharField(
        _("role"),
        max_length=20,
        choices=Role.choices,
        default=Role.PATIENT,
        help_text=_("Role of the user on the platform."),
    )

    def __str__(self) -> str:
        """Return the username and role for admin displays."""
        return f"{self.get_username()} ({self.get_role_display()})"
