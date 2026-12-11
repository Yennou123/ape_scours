"""Consented shares and emergency access records.

These models never hold medical data: they only describe who may read, for how
long, and under which justification. The audit log records every use.
"""

from __future__ import annotations

from datetime import timedelta

from django.contrib.auth.hashers import check_password
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

#: Default lifetime of a share code, as required by the specification.
DEFAULT_SHARE_TTL = timedelta(minutes=15)

#: Maximum lifetime of an emergency access, as required by scenario 6.1.
EMERGENCY_ACCESS_TTL = timedelta(minutes=60)


class ShareGrant(models.Model):
    """Temporary, revocable share of a medical file with one doctor."""

    class Scope(models.TextChoices):
        """What the doctor may do during the share."""

        READ = "read", _("Read only")
        READ_WRITE = "read_write", _("Read and write")

    patient = models.ForeignKey(
        "patients.PatientProfile",
        on_delete=models.CASCADE,
        related_name="share_grants",
        verbose_name=_("patient"),
    )
    doctor = models.ForeignKey(
        "hospitals.DoctorProfile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="share_grants",
        verbose_name=_("doctor"),
    )
    code_hash = models.CharField(_("code hash"), max_length=255)
    scope = models.CharField(
        _("scope"),
        max_length=16,
        choices=Scope.choices,
        default=Scope.READ,
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    expires_at = models.DateTimeField(_("expires at"))
    redeemed_at = models.DateTimeField(_("redeemed at"), null=True, blank=True)
    revoked_at = models.DateTimeField(_("revoked at"), null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = _("share grant")
        verbose_name_plural = _("share grants")
        indexes = [
            models.Index(
                fields=["expires_at", "revoked_at"],
                name="access_share_usable_idx",
            ),
        ]

    def __str__(self) -> str:
        """Return a neutral identification of the share."""
        return f"share grant #{self.pk} for patient #{self.patient_id}"

    @property
    def is_expired(self) -> bool:
        """Return whether the share window has passed."""
        return timezone.now() >= self.expires_at

    @property
    def is_revoked(self) -> bool:
        """Return whether the patient revoked the share."""
        return self.revoked_at is not None

    @property
    def is_usable(self) -> bool:
        """Return whether the share may still be redeemed."""
        return not self.is_revoked and not self.is_expired

    @property
    def allows_write(self) -> bool:
        """Return whether the doctor may add entries."""
        return self.scope == self.Scope.READ_WRITE

    def check_code(self, raw_code: str) -> bool:
        """Compare a submitted code with the stored Argon2 hash."""
        return check_password((raw_code or "").strip().upper(), self.code_hash)


class EmergencyAccess(models.Model):
    """Break-glass access to one emergency sheet, fully traced."""

    class Reason(models.TextChoices):
        """Predefined justifications for an emergency access."""

        UNCONSCIOUS = "unconscious", _("Patient unconscious")
        ACCIDENT = "accident", _("Accident")
        INCAPACITATED = "incapacitated", _("Patient unable to consent")
        LIFE_THREATENING = "life_threatening", _("Life-threatening emergency")
        OTHER = "other", _("Other")

    doctor = models.ForeignKey(
        "hospitals.DoctorProfile",
        on_delete=models.PROTECT,
        related_name="emergency_accesses",
        verbose_name=_("doctor"),
    )
    patient = models.ForeignKey(
        "patients.PatientProfile",
        on_delete=models.PROTECT,
        related_name="emergency_accesses",
        verbose_name=_("patient"),
    )
    reason = models.CharField(_("reason"), max_length=32, choices=Reason.choices)
    comment = models.CharField(_("comment"), max_length=500, blank=True)
    started_at = models.DateTimeField(_("started at"), auto_now_add=True)
    expires_at = models.DateTimeField(_("expires at"))
    ended_at = models.DateTimeField(_("ended at"), null=True, blank=True)

    class Meta:
        ordering = ("-started_at", "-id")
        verbose_name = _("emergency access")
        verbose_name_plural = _("emergency accesses")
        constraints = [
            models.UniqueConstraint(
                fields=["doctor", "patient"],
                condition=models.Q(ended_at__isnull=True),
                name="access_single_open_emergency",
            ),
        ]

    def __str__(self) -> str:
        """Return a neutral identification of the access."""
        return f"emergency access #{self.pk} by doctor #{self.doctor_id}"

    @property
    def is_expired(self) -> bool:
        """Return whether the access window has passed."""
        return timezone.now() >= self.expires_at

    @property
    def is_open(self) -> bool:
        """Return whether the access is still running."""
        return self.ended_at is None and not self.is_expired
