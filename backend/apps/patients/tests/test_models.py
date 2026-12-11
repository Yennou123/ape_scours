"""Tests for patient profiles and encrypted medical entries."""

from __future__ import annotations

import pytest
from django.core.exceptions import ValidationError

from apps.accounts.models import User
from apps.patients import crypto
from apps.patients.crypto import EncryptionError
from apps.patients.models import MedicalEntry
from apps.patients.services import (
    add_entry,
    delete_entry,
    get_or_create_profile,
    read_entry,
    update_entry,
)

pytestmark = pytest.mark.django_db

ALLERGY = {"substance": "fictitious-peanut", "reaction": "rash", "severity": "moderate"}
MEDICATION = {"name": "fictitious-drug", "dose": "1 fictitious unit"}


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-patient",
        password="fictitious-password-for-tests",
        role=User.Role.PATIENT,
    )


@pytest.fixture
def profile(patient: User):
    """Return the patient profile, created with its data key."""
    return get_or_create_profile(patient)


def test_profile_wraps_a_dedicated_data_key(profile) -> None:
    """The profile holds a wrapped 32-byte data key."""
    assert profile.wrapped_data_key.startswith(crypto.PREFIX)
    assert len(profile.get_data_key()) == crypto.KEY_SIZE


def test_profiles_get_distinct_data_keys(profile, patient: User) -> None:
    """Two patients never share a data key."""
    other = User.objects.create_user(
        username="fictitious-other-patient",
        password="fictitious-password-for-tests",
        role=User.Role.PATIENT,
    )

    assert get_or_create_profile(other).get_data_key() != profile.get_data_key()


def test_profile_is_reused_for_the_same_user(profile, patient: User) -> None:
    """Asking twice returns the same profile and keeps the data key."""
    same = get_or_create_profile(patient)

    assert same.pk == profile.pk
    assert same.wrapped_data_key == profile.wrapped_data_key


def test_entry_roundtrip_stores_no_plaintext(profile) -> None:
    """An entry is readable and stays encrypted in the database."""
    entry = add_entry(profile, MedicalEntry.EntryType.ALLERGY, ALLERGY)

    assert read_entry(entry) == ALLERGY

    stored = MedicalEntry.objects.values_list("payload", flat=True).get(pk=entry.pk)
    assert stored.startswith(crypto.PREFIX)
    assert "peanut" not in stored


def test_include_in_emergency_is_opt_in(profile) -> None:
    """Entries stay out of the emergency sheet unless asked."""
    plain = add_entry(profile, MedicalEntry.EntryType.ALLERGY, ALLERGY)
    flagged = add_entry(
        profile,
        MedicalEntry.EntryType.CONDITION,
        {"name": "fictitious-condition"},
        include_in_emergency=True,
    )

    assert plain.include_in_emergency is False
    assert flagged.include_in_emergency is True


def test_plaintext_payload_is_refused(profile) -> None:
    """The model refuses to persist a plaintext payload."""
    entry = MedicalEntry(
        patient=profile,
        entry_type=MedicalEntry.EntryType.ALLERGY,
        payload='{"substance": "fictitious-peanut"}',
    )

    with pytest.raises(ValueError, match="encrypted payload"):
        entry.save()

    assert MedicalEntry.objects.count() == 0


def test_unknown_entry_type_is_refused(profile) -> None:
    """The service only accepts declared entry types."""
    with pytest.raises(ValueError, match="Unknown medical entry type"):
        add_entry(profile, "intruder", ALLERGY)


def test_payload_must_be_a_dictionary(profile) -> None:
    """A payload that is not an object is refused."""
    with pytest.raises(ValueError, match="must be a dictionary"):
        add_entry(profile, MedicalEntry.EntryType.ALLERGY, ["fictitious"])


def test_entry_of_another_patient_cannot_be_read(profile, patient: User) -> None:
    """A ciphertext moved to another patient no longer decrypts."""
    other = User.objects.create_user(
        username="fictitious-intruder",
        password="fictitious-password-for-tests",
        role=User.Role.PATIENT,
    )
    other_profile = get_or_create_profile(other)
    entry = add_entry(profile, MedicalEntry.EntryType.ALLERGY, ALLERGY)
    entry.patient = other_profile

    with pytest.raises(EncryptionError):
        read_entry(entry)


def test_swapped_payload_is_detected(profile) -> None:
    """Copying a valid ciphertext onto another entry is detected."""
    allergy = add_entry(profile, MedicalEntry.EntryType.ALLERGY, ALLERGY)
    medication = add_entry(profile, MedicalEntry.EntryType.MEDICATION, MEDICATION)

    MedicalEntry.objects.filter(pk=allergy.pk).update(payload=medication.payload)
    allergy.refresh_from_db()

    with pytest.raises(EncryptionError):
        read_entry(allergy)


def test_update_entry_reencrypts(profile) -> None:
    """Updating an entry changes the ciphertext and keeps it readable."""
    entry = add_entry(profile, MedicalEntry.EntryType.MEDICATION, MEDICATION)
    previous = entry.payload

    update_entry(entry, {"name": "fictitious-other-drug"})

    entry.refresh_from_db()
    assert entry.payload != previous
    assert read_entry(entry) == {"name": "fictitious-other-drug"}
    assert "fictitious-other-drug" not in entry.payload


def test_invalid_entry_type_fails_model_validation(profile) -> None:
    """A type outside the declared choices fails model validation."""
    entry = add_entry(profile, MedicalEntry.EntryType.ALLERGY, ALLERGY)
    entry.entry_type = "intruder"

    with pytest.raises(ValidationError) as exc_info:
        entry.full_clean()

    assert "entry_type" in exc_info.value.message_dict


def test_deleting_the_entry_removes_it(profile) -> None:
    """A patient can erase an entry."""
    entry = add_entry(profile, MedicalEntry.EntryType.HISTORY, {"note": "fictitious"})

    delete_entry(entry)

    assert MedicalEntry.objects.filter(pk=entry.pk).exists() is False


def test_deleting_the_profile_removes_its_entries(profile) -> None:
    """Deleting the profile cascades to its medical entries."""
    add_entry(profile, MedicalEntry.EntryType.ALLERGY, ALLERGY)

    profile.delete()

    assert MedicalEntry.objects.count() == 0
