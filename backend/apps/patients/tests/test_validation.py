"""Tests for declared versus doctor-validated medical entries (section 4.3)."""

from __future__ import annotations

import pytest
from django.urls import reverse

from apps.access.models import ShareGrant
from apps.access.services import create_share_grant
from apps.accounts.models import User
from apps.hospitals.models import DoctorProfile, Hospital
from apps.patients.models import MedicalEntry
from apps.patients.services import (
    add_entry,
    get_or_create_profile,
    read_entry,
    update_entry,
)

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-validation-patient",
        email="fictitious-validation-patient@example.test",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def profile(patient: User):
    """Return the patient's profile with a real wrapped key."""
    return get_or_create_profile(patient)


@pytest.fixture
def validated_entry(patient, profile) -> MedicalEntry:
    """Return an entry added by a doctor during a read-write share."""
    hospital = Hospital.objects.create(
        name="Fictitious Validation Hospital",
        status=Hospital.Status.ACTIVE,
    )
    doctor = DoctorProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-validation-doctor",
            password=PASSWORD,
            role=User.Role.DOCTOR,
        ),
        hospital=hospital,
    )
    from apps.patients.services import add_validated_entry

    return add_validated_entry(
        profile,
        doctor,
        MedicalEntry.EntryType.ALLERGY,
        {"substance": "fictitious-dust"},
    )


def test_patient_creation_is_declared(profile) -> None:
    """Entries created by the patient start as declared."""
    entry = add_entry(profile, MedicalEntry.EntryType.HISTORY, {"note": "fictitious"})

    assert entry.validation_status == MedicalEntry.Validation.DECLARED
    assert entry.validated_by_id is None
    assert entry.validated_at is None


def test_update_entry_resets_validation(profile, validated_entry) -> None:
    """Modifying the content makes it declared by the patient again."""
    updated = update_entry(validated_entry, {"substance": "fictitious-changed"})

    assert read_entry(updated) == {"substance": "fictitious-changed"}
    assert updated.validation_status == MedicalEntry.Validation.DECLARED
    assert updated.validated_by_id is None
    assert updated.validated_by_name == ""
    assert updated.validated_hospital_name == ""
    assert updated.validated_at is None


def test_patient_patch_of_payload_resets_validation(client, patient, validated_entry) -> None:
    """PATCH with a new payload removes the doctor mention."""
    client.force_login(patient)

    response = client.patch(
        reverse("patient-entry-detail", kwargs={"uid": validated_entry.uid}),
        data={"payload": {"substance": "fictitious-changed"}},
        content_type="application/json",
    )

    assert response.status_code == 200
    assert response.json()["validation_status"] == MedicalEntry.Validation.DECLARED
    assert response.json()["validated_by_name"] == ""
    validated_entry.refresh_from_db()
    assert validated_entry.validated_by_id is None


def test_patient_patch_of_emergency_flag_keeps_validation(client, patient, validated_entry) -> None:
    """Choosing emergency-sheet inclusion does not alter the validation."""
    client.force_login(patient)

    response = client.patch(
        reverse("patient-entry-detail", kwargs={"uid": validated_entry.uid}),
        data={"include_in_emergency": True},
        content_type="application/json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["validation_status"] == MedicalEntry.Validation.VALIDATED
    assert body["validated_by_name"] == "fictitious-validation-doctor"
    assert body["include_in_emergency"] is True


def test_patient_export_contains_validation_metadata(client, patient, profile) -> None:
    """The JSON export states who validated an entry."""
    hospital = Hospital.objects.create(
        name="Fictitious Export Validation Hospital",
        status=Hospital.Status.ACTIVE,
    )
    doctor = DoctorProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-export-validation-doctor",
            password=PASSWORD,
            role=User.Role.DOCTOR,
        ),
        hospital=hospital,
    )
    from apps.patients.services import add_validated_entry

    add_validated_entry(
        profile,
        doctor,
        MedicalEntry.EntryType.CONDITION,
        {"label": "fictitious condition"},
    )
    create_share_grant(profile, scope=ShareGrant.Scope.READ)
    client.force_login(patient)

    body = client.get(reverse("patient-export")).json()

    entry = body["entries"][0]
    assert entry["validation_status"] == "validated"
    assert entry["validated_by_name"] == "fictitious-export-validation-doctor"
    assert entry["validated_hospital_name"] == "Fictitious Export Validation Hospital"
    assert entry["validated_at"] is not None
