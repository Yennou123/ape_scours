"""Patient profile, emergency card and encrypted medical entries."""

from __future__ import annotations

import secrets
import uuid
from typing import Any

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.patients import crypto

#: Size of the opaque emergency card token, in bytes before encoding.
CARD_TOKEN_BYTES = 32


class PatientProfile(models.Model):
    """Medical file owner.

    The per-patient data key is stored encrypted by the master key, so the
    database alone never holds a usable key.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="patient_profile",
        limit_choices_to={"role": "patient"},
    )
    wrapped_data_key = models.CharField(_("wrapped data key"), max_length=255, editable=False)
    secret_code_hash = models.CharField(
        _("secret code hash"),
        max_length=255,
        blank=True,
        default="",
        editable=False,
    )
    secret_code_failed_attempts = models.PositiveSmallIntegerField(
        _("secret code failed attempts"),
        default=0,
        editable=False,
    )
    secret_code_locked_until = models.DateTimeField(
        _("secret code locked until"),
        null=True,
        blank=True,
        editable=False,
    )
    encrypted_phone = models.TextField(
        _("encrypted phone"),
        blank=True,
        default="",
        editable=False,
    )
    phone_verified_at = models.DateTimeField(
        _("phone verified at"),
        null=True,
        blank=True,
        editable=False,
    )
    sms_notifications_enabled = models.BooleanField(
        _("SMS notifications enabled"),
        default=False,
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        verbose_name = _("patient profile")
        verbose_name_plural = _("patient profiles")

    def __str__(self) -> str:
        """Return a neutral identification of the profile."""
        return f"patient profile #{self.pk}"

    def get_data_key(self) -> bytes:
        """Return the decrypted per-patient data key."""
        return crypto.unwrap_data_key(self.wrapped_data_key)


class PhoneVerificationChallenge(models.Model):
    """Short-lived SMS one-time code challenge for one patient phone number.

    Both the candidate number and the code are stored protected: the phone
    is encrypted with the patient's data key and the code is hashed with
    Argon2. A challenge is consumed after success, too many failures,
    expiration or replacement by a newer request.
    """

    uid = models.UUIDField(_("uid"), default=uuid.uuid4, unique=True, editable=False)
    patient = models.ForeignKey(
        PatientProfile,
        on_delete=models.CASCADE,
        related_name="phone_challenges",
        verbose_name=_("patient"),
    )
    encrypted_phone = models.TextField(_("encrypted phone"))
    code_hash = models.CharField(_("code hash"), max_length=255)
    attempts = models.PositiveSmallIntegerField(_("attempts"), default=0)
    expires_at = models.DateTimeField(_("expires at"))
    consumed_at = models.DateTimeField(_("consumed at"), null=True, blank=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    class Meta:
        verbose_name = _("phone verification challenge")
        verbose_name_plural = _("phone verification challenges")
        indexes = [
            models.Index(
                fields=["patient", "created_at"],
                name="patients_phone_challenge_idx",
            ),
        ]

    def __str__(self) -> str:
        """Return a neutral identification, never the phone or the code."""
        return f"phone challenge #{self.pk} of patient #{self.patient_id}"


class MedicalEntry(models.Model):
    """One medical fact, stored as an encrypted JSON payload.

    The plaintext payload never reaches the database: ``payload`` must hold a
    versioned ciphertext produced by :mod:`apps.patients.crypto`. Reads must go
    through :func:`apps.patients.services.read_entry`.
    """

    class EntryType(models.TextChoices):
        """Kinds of entries a patient can record."""

        BLOOD_GROUP = "blood_group", _("Blood group")
        ALLERGY = "allergy", _("Allergy")
        CONDITION = "condition", _("Chronic condition")
        MEDICATION = "medication", _("Ongoing medication")
        HISTORY = "history", _("Medical history")
        EMERGENCY_CONTACT = "emergency_contact", _("Emergency contact")

    class Validation(models.TextChoices):
        """Whether the entry is declared by the patient or validated by a doctor."""

        DECLARED = "declared", _("Declared by the patient")
        VALIDATED = "validated", _("Validated by a doctor")

    uid = models.UUIDField(_("uid"), default=uuid.uuid4, unique=True, editable=False)
    patient = models.ForeignKey(
        PatientProfile,
        on_delete=models.CASCADE,
        related_name="entries",
        verbose_name=_("patient"),
    )
    entry_type = models.CharField(
        _("entry type"),
        max_length=32,
        choices=EntryType.choices,
        db_index=True,
    )
    payload = models.TextField(_("encrypted payload"))
    include_in_emergency = models.BooleanField(
        _("include in emergency sheet"),
        default=False,
        help_text=_("Whether this entry appears on the emergency sheet."),
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)
    validation_status = models.CharField(
        _("validation status"),
        max_length=16,
        choices=Validation.choices,
        default=Validation.DECLARED,
    )
    validated_by = models.ForeignKey(
        "hospitals.DoctorProfile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="validated_entries",
        verbose_name=_("validated by"),
    )
    validated_by_name = models.CharField(
        _("validator name"),
        max_length=150,
        blank=True,
        default="",
    )
    validated_hospital_name = models.CharField(
        _("validator hospital"),
        max_length=200,
        blank=True,
        default="",
    )
    validated_at = models.DateTimeField(_("validated at"), null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = _("medical entry")
        verbose_name_plural = _("medical entries")
        indexes = [
            models.Index(fields=["patient", "entry_type"], name="patients_entry_lookup_idx"),
        ]

    def __str__(self) -> str:
        """Return the type and owner, never the payload."""
        return f"{self.get_entry_type_display()} of patient #{self.patient_id}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Refuse to persist anything that is not an encrypted payload."""
        if not isinstance(self.payload, str) or not self.payload.startswith(crypto.PREFIX):
            raise ValueError("Medical entries must store an encrypted payload.")
        super().save(*args, **kwargs)

    def mark_declared(self) -> None:
        """Clear the doctor validation: the content is attributed to the patient again."""
        self.validation_status = self.Validation.DECLARED
        self.validated_by = None
        self.validated_by_name = ""
        self.validated_hospital_name = ""
        self.validated_at = None


def generate_card_token() -> str:
    """Return a fresh opaque card token (never contains medical data)."""
    return secrets.token_urlsafe(CARD_TOKEN_BYTES)


class EmergencyCard(models.Model):
    """Printed card carrying an opaque, regenerable identifier.

    The token is not a secret medical payload: it only lets an authenticated
    doctor look up the patient's emergency sheet. Regenerating it invalidates
    the previous printed card.
    """

    patient = models.OneToOneField(
        PatientProfile,
        on_delete=models.CASCADE,
        related_name="emergency_card",
        verbose_name=_("patient"),
    )
    token = models.CharField(
        _("token"),
        max_length=64,
        unique=True,
        editable=False,
        default=generate_card_token,
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        verbose_name = _("emergency card")
        verbose_name_plural = _("emergency cards")

    def __str__(self) -> str:
        """Return a neutral identification of the card."""
        return f"emergency card of patient #{self.patient_id}"

    def regenerate(self) -> None:
        """Replace the token, invalidating the previously printed card."""
        self.token = generate_card_token()
        self.save(update_fields=["token", "updated_at"])
