"""Hospitals, doctors and one-time activation codes."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

if TYPE_CHECKING:
    from apps.accounts.models import User as UserModel

#: Validity of an activation code, as required by AUTH-07.
ACTIVATION_CODE_TTL = timedelta(hours=72)

#: Window used to count a doctor's emergency accesses for HOP-05.
EMERGENCY_ALERT_WINDOW = timedelta(hours=24)

#: Default number of emergency accesses raising an alert.
DEFAULT_EMERGENCY_ALERT_THRESHOLD = 5

#: Upper bound accepted for the configurable threshold.
MAX_EMERGENCY_ALERT_THRESHOLD = 100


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
    emergency_access_alert_threshold = models.PositiveSmallIntegerField(
        _("emergency access alert threshold"),
        default=DEFAULT_EMERGENCY_ALERT_THRESHOLD,
        validators=[
            MinValueValidator(1),
            MaxValueValidator(MAX_EMERGENCY_ALERT_THRESHOLD),
        ],
        help_text=_("Number of emergency accesses by one doctor in 24 hours that raises an alert."),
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
    """One-time, hashed activation code, for a doctor or a hospital administrator."""

    class Purpose(models.TextChoices):
        """Account type the code unlocks."""

        DOCTOR = "doctor", _("Doctor")
        HOSPITAL_ADMIN = "hospital_admin", _("Hospital administrator")

    purpose = models.CharField(
        _("purpose"),
        max_length=20,
        choices=Purpose.choices,
        default=Purpose.DOCTOR,
    )
    doctor = models.OneToOneField(
        DoctorProfile,
        on_delete=models.CASCADE,
        related_name="activation_code",
        null=True,
        blank=True,
    )
    hospital_admin = models.OneToOneField(
        "HospitalAdminProfile",
        on_delete=models.CASCADE,
        related_name="activation_code",
        null=True,
        blank=True,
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
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(purpose="doctor", doctor__isnull=False, hospital_admin__isnull=True)
                    | models.Q(
                        purpose="hospital_admin",
                        doctor__isnull=True,
                        hospital_admin__isnull=False,
                    )
                ),
                name="hospitals_code_single_target",
            ),
        ]

    def __str__(self) -> str:
        """Return the owner, never the code."""
        return f"activation code for {self.purpose} #{self.target_profile_id}"

    @property
    def target_profile(self) -> DoctorProfile | HospitalAdminProfile:
        """Return the profile awaiting activation."""
        if self.purpose == self.Purpose.DOCTOR:
            return self.doctor
        return self.hospital_admin

    @property
    def target_profile_id(self) -> int | None:
        """Return the identifier of the profile awaiting activation."""
        return self.doctor_id if self.purpose == self.Purpose.DOCTOR else self.hospital_admin_id

    @property
    def target_user(self) -> UserModel:
        """Return the account awaiting activation."""
        return self.target_profile.user

    @property
    def target_hospital(self) -> Hospital:
        """Return the hospital the future account belongs to."""
        return self.target_profile.hospital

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
        return check_password((raw_code or "").strip().upper(), self.code_hash)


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
