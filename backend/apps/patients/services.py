"""Patient services: profile creation and encrypted medical entries.

Every write goes through this module: it is the only place that holds the
plaintext payload and the per-patient data key.
"""

from __future__ import annotations

import re
import uuid
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record_event
from apps.patients import crypto
from apps.patients.contacts import normalize_emergency_contact
from apps.patients.models import EmergencyCard, MedicalEntry, PatientProfile

if TYPE_CHECKING:
    from apps.accounts.models import User

#: Minimum length of the file secret code, as required by AUTH-03.
SECRET_CODE_MIN_LENGTH = 6
SECRET_CODE_MAX_LENGTH = 12
SECRET_CODE_PATTERN = re.compile(rf"^\d{{{SECRET_CODE_MIN_LENGTH},{SECRET_CODE_MAX_LENGTH}}}$")

#: Failed attempts before a temporary lock.
SECRET_CODE_MAX_ATTEMPTS = 5
SECRET_CODE_LOCK_DURATION = timedelta(minutes=15)


class SecretCodeError(Exception):
    """The secret code is missing, malformed or incorrect."""


class SecretCodeLocked(SecretCodeError):
    """Too many failures: the secret code is temporarily locked."""


def build_entry_aad(profile: PatientProfile, entry_uid: uuid.UUID) -> bytes:
    """Bind a ciphertext to its patient and its entry."""
    return crypto.build_aad("patient", profile.pk, "medical_entry", entry_uid, "payload")


def get_or_create_profile(user: User) -> PatientProfile:
    """Return the patient profile, creating it with a fresh data key if needed."""
    with transaction.atomic():
        profile, _ = PatientProfile.objects.get_or_create(
            user=user,
            defaults={"wrapped_data_key": crypto.wrap_data_key(crypto.generate_data_key())},
        )
    return profile


def add_entry(
    profile: PatientProfile,
    entry_type: str,
    payload: dict[str, Any],
    *,
    include_in_emergency: bool = False,
) -> MedicalEntry:
    """Encrypt and store a new medical entry."""
    if not isinstance(payload, dict):
        raise ValueError("A medical entry payload must be a dictionary.")
    if entry_type not in MedicalEntry.EntryType.values:
        raise ValueError("Unknown medical entry type.")
    if entry_type == MedicalEntry.EntryType.EMERGENCY_CONTACT:
        payload = normalize_emergency_contact(payload)

    entry = MedicalEntry(
        patient=profile,
        entry_type=entry_type,
        include_in_emergency=include_in_emergency,
    )
    entry.payload = crypto.encrypt_json(
        profile.get_data_key(),
        payload,
        aad=build_entry_aad(profile, entry.uid),
    )
    entry.save()
    return entry


def add_validated_entry(
    profile: PatientProfile,
    doctor,
    entry_type: str,
    payload: dict[str, Any],
) -> MedicalEntry:
    """Store an entry added by a doctor during a read-write share (MED-03).

    The entry is marked validated and keeps the doctor and hospital names as
    snapshots, so the mention survives a later account removal. Emergency sheet
    inclusion stays under the patient's control: it starts excluded.
    """
    with transaction.atomic():
        entry = add_entry(
            profile,
            entry_type,
            payload,
            include_in_emergency=False,
        )
        entry.validation_status = MedicalEntry.Validation.VALIDATED
        entry.validated_by = doctor
        entry.validated_by_name = doctor.user.get_username()
        entry.validated_hospital_name = doctor.hospital.name
        entry.validated_at = timezone.now()
        entry.save(
            update_fields=[
                "validation_status",
                "validated_by",
                "validated_by_name",
                "validated_hospital_name",
                "validated_at",
                "updated_at",
            ]
        )
    return entry


def read_entry(entry: MedicalEntry) -> dict[str, Any]:
    """Decrypt an entry for its owner or an authorised reader."""
    return crypto.decrypt_json(
        entry.patient.get_data_key(),
        entry.payload,
        aad=build_entry_aad(entry.patient, entry.uid),
    )


def update_entry(entry: MedicalEntry, payload: dict[str, Any]) -> MedicalEntry:
    """Replace the payload of an entry, re-encrypting it.

    Modified content is no longer attributed to a doctor: the entry falls
    back to "declared by the patient".
    """
    if not isinstance(payload, dict):
        raise ValueError("A medical entry payload must be a dictionary.")
    if entry.entry_type == MedicalEntry.EntryType.EMERGENCY_CONTACT:
        payload = normalize_emergency_contact(payload)

    entry.payload = crypto.encrypt_json(
        entry.patient.get_data_key(),
        payload,
        aad=build_entry_aad(entry.patient, entry.uid),
    )
    entry.mark_declared()
    entry.save()
    return entry


def delete_entry(entry: MedicalEntry) -> None:
    """Delete an entry."""
    entry.delete()


def get_or_create_card(profile: PatientProfile) -> EmergencyCard:
    """Return the patient's emergency card, creating it once."""
    with transaction.atomic():
        card, _ = EmergencyCard.objects.get_or_create(patient=profile)
    return card


def regenerate_card(profile: PatientProfile) -> EmergencyCard:
    """Replace the card token, invalidating the previously printed card."""
    with transaction.atomic():
        card, created = EmergencyCard.objects.get_or_create(patient=profile)
        if not created:
            card.regenerate()
        record_event(
            profile.user,
            "emergency_card.regenerated",
            target_type="emergency_card",
            target_id=card.pk,
        )
    return card


def validate_secret_code(code: str) -> None:
    """Refuse anything that is not a 6 to 12 digit code."""
    if not isinstance(code, str) or SECRET_CODE_PATTERN.fullmatch(code) is None:
        raise SecretCodeError("The secret code must contain 6 to 12 digits.")


def is_secret_code_locked(profile: PatientProfile) -> bool:
    """Return whether the secret code is temporarily locked."""
    return (
        profile.secret_code_locked_until is not None
        and timezone.now() < profile.secret_code_locked_until
    )


def set_secret_code(
    profile: PatientProfile,
    new_code: str,
    *,
    current_code: str = "",
) -> None:
    """Set or change the file secret code (Argon2, never in clear)."""
    validate_secret_code(new_code)

    if profile.secret_code_hash and not verify_secret_code(profile, current_code):
        raise SecretCodeError("The current secret code is incorrect.")

    with transaction.atomic():
        profile.secret_code_hash = make_password(new_code)
        profile.secret_code_failed_attempts = 0
        profile.secret_code_locked_until = None
        profile.save(
            update_fields=[
                "secret_code_hash",
                "secret_code_failed_attempts",
                "secret_code_locked_until",
                "updated_at",
            ]
        )
        record_event(
            profile.user,
            "secret_code.set",
            target_type="patient",
            target_id=profile.pk,
        )


@transaction.atomic
def verify_secret_code(profile: PatientProfile, code: str) -> bool:
    """Check the secret code, locking it after too many failures."""
    if not profile.secret_code_hash:
        raise SecretCodeError("No secret code is set.")

    if is_secret_code_locked(profile):
        raise SecretCodeLocked("Too many failures, the secret code is locked.")

    if profile.secret_code_locked_until is not None:
        # The lock has expired: start a fresh window.
        profile.secret_code_locked_until = None
        profile.secret_code_failed_attempts = 0

    if code and check_password(code, profile.secret_code_hash):
        profile.secret_code_failed_attempts = 0
        profile.save(
            update_fields=[
                "secret_code_failed_attempts",
                "secret_code_locked_until",
                "updated_at",
            ]
        )
        return True

    profile.secret_code_failed_attempts += 1
    if profile.secret_code_failed_attempts >= SECRET_CODE_MAX_ATTEMPTS:
        profile.secret_code_locked_until = timezone.now() + SECRET_CODE_LOCK_DURATION
    profile.save(
        update_fields=[
            "secret_code_failed_attempts",
            "secret_code_locked_until",
            "updated_at",
        ]
    )
    record_event(
        profile.user,
        "secret_code.failed",
        target_type="patient",
        target_id=profile.pk,
    )
    return False
