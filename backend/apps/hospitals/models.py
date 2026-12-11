"""Hospitals, doctors and one-time activation codes."""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

#: Validity of an activation code, as required by AUTH-07.
ACTIVATION_CODE_TTL = timedelta(hours=72)


class Hospital(models.Model):
    """Hospital validated by the super administrator."""

    class Status(models.TextChoices):
        """Lifecycle of a hospital."""

        PENDING = "pending", _("Pending")
        ACTIVE = "active", _("Active")
        SUSPENDED = "suspended", _("Suspended")

    name = models.CharField(_("name"), max_length=200)
    status = models.CharField(
        _("status"),
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        ordering = ("name", "pk")
        verbose_name = _("hospital")
        verbose_name_plural = _("hospitals")

    def __str__(self) -> str:
        """Return the hospital name."""
        return self.name

    @property
    def is_active(self) -> bool:
        """Return whether doctors of this hospital may sign in."""
        return self.status == self.Status.ACTIVE


class DoctorProfile(models.Model):
    """Doctor account, attached to exactly one hospital."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="doctor_profile",
        limit_choices_to={"role": "doctor"},
    )
    hospital = models.ForeignKey(
        Hospital,
        on_delete=models.PROTECT,
        related_name="doctors",
        verbose_name=_("hospital"),
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    class Meta:
        verbose_name = _("doctor profile")
        verbose_name_plural = _("doctor profiles")

    def __str__(self) -> str:
        """Return a neutral identification of the doctor."""
        return f"doctor #{self.pk}"


class ActivationCode(models.Model):
    """One-time, hashed activation code for a doctor account."""

    doctor = models.OneToOneField(
        DoctorProfile,
        on_delete=models.CASCADE,
        related_name="activation_code",
    )
    code_hash = models.CharField(_("code hash"), max_length=255)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_activation_codes",
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    expires_at = models.DateTimeField(_("expires at"))
    used_at = models.DateTimeField(_("used at"), null=True, blank=True)

    class Meta:
        verbose_name = _("activation code")
        verbose_name_plural = _("activation codes")
        indexes = [
            models.Index(fields=["used_at", "expires_at"], name="hospitals_code_usable_idx"),
        ]

    def __str__(self) -> str:
        """Return the owner, never the code."""
        return f"activation code for doctor #{self.doctor_id}"

    @property
    def is_expired(self) -> bool:
        """Return whether the code passed its expiry."""
        return timezone.now() >= self.expires_at

    @property
    def is_usable(self) -> bool:
        """Return whether the code can still be consumed."""
        return self.used_at is None and not self.is_expired

    def check_code(self, raw_code: str) -> bool:
        """Compare a submitted code with the stored Argon2 hash."""
        return check_password(raw_code, self.code_hash)


class HospitalAdminProfile(models.Model):
    """Administrator of exactly one hospital.

    The role manages doctor accounts only: it never reaches medical data.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="hospital_admin_profile",
        limit_choices_to={"role": "hospital_admin"},
    )
    hospital = models.ForeignKey(
        Hospital,
        on_delete=models.PROTECT,
        related_name="admins",
        verbose_name=_("hospital"),
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    class Meta:
        verbose_name = _("hospital administrator profile")
        verbose_name_plural = _("hospital administrator profiles")

    def __str__(self) -> str:
        """Return a neutral identification of the administrator."""
        return f"hospital admin #{self.pk}"
