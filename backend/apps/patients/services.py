"""Patient services: profile creation and encrypted medical entries.

Every write goes through this module: it is the only place that holds the
plaintext payload and the per-patient data key.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from django.db import transaction

from apps.audit.services import record_event
from apps.patients import crypto
from apps.patients.models import EmergencyCard, MedicalEntry, PatientProfile

if TYPE_CHECKING:
    from apps.accounts.models import User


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


def read_entry(entry: MedicalEntry) -> dict[str, Any]:
    """Decrypt an entry for its owner or an authorised reader."""
    return crypto.decrypt_json(
        entry.patient.get_data_key(),
        entry.payload,
        aad=build_entry_aad(entry.patient, entry.uid),
    )


def update_entry(entry: MedicalEntry, payload: dict[str, Any]) -> MedicalEntry:
    """Replace the payload of an entry, re-encrypting it."""
    if not isinstance(payload, dict):
        raise ValueError("A medical entry payload must be a dictionary.")

    entry.payload = crypto.encrypt_json(
        entry.patient.get_data_key(),
        payload,
        aad=build_entry_aad(entry.patient, entry.uid),
    )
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
