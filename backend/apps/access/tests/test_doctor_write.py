"""Tests for doctor write access during a read-write share (MED-03)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from apps.access.models import EmergencyAccess, ShareGrant
from apps.access.services import (
    create_emergency_access,
    create_share_grant,
    redeem_share_grant,
    revoke_share_grant,
)
from apps.accounts.models import User
from apps.audit.api import AuditUnavailable
from apps.audit.models import AuditLog
from apps.hospitals.models import DoctorProfile, Hospital
from apps.patients.models import MedicalEntry
from apps.patients.services import add_entry, get_or_create_card, get_or_create_profile
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
ALLERGY = {"substance": "fictitious-latex", "severity": "high"}
WRITE_ENTRY = {
    "entry_type": MedicalEntry.EntryType.ALLERGY,
    "payload": {"substance": "fictitious-pollen", "reaction": "rhinitis"},
}


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh throttle counter."""
    cache.clear()


@pytest.fixture
def patient():
    """Return a patient profile made through the real service (usable key)."""
    user = User.objects.create_user(
        username="fictitious-write-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    return get_or_create_profile(user)


@pytest.fixture
def doctor_client(client, doctor: DoctorProfile):
    """Return a client logged in as the first doctor."""
    client.force_login(doctor.user)
    return client


def entries_url(patient) -> str:
    """Return the doctor entries URL for one patient."""
    return reverse("doctor-patient-entries", kwargs={"patient_id": patient.pk})


def bind_share(patient, doctor: DoctorProfile, scope: str) -> ShareGrant:
    """Create and redeem a share for the doctor."""
    grant, raw_code = create_share_grant(patient, scope=scope)
    return redeem_share_grant(raw_code, doctor)


def test_doctor_write_adds_a_validated_entry(doctor_client, doctor: DoctorProfile, patient) -> None:
    """A read-write share lets the doctor add a validated entry, journalised."""
    grant = bind_share(patient, doctor, ShareGrant.Scope.READ_WRITE)

    response = doctor_client.post(
        entries_url(patient),
        data=WRITE_ENTRY,
        content_type="application/json",
    )

    assert response.status_code == 201
    body = response.json()
    assert body["payload"] == WRITE_ENTRY["payload"]
    assert body["validation_status"] == MedicalEntry.Validation.VALIDATED
    assert body["validated_by_name"] == doctor.user.get_username()
    assert body["validated_hospital_name"] == doctor.hospital.name
    assert body["validated_at"] is not None
    assert body["include_in_emergency"] is False

    entry = MedicalEntry.objects.get(patient=patient)
    assert entry.validated_by_id == doctor.pk
    assert "fictitious-pollen" not in entry.payload

    audit = AuditLog.objects.get(action="doctor.entry.create")
    assert audit.actor_id == doctor.user.pk
    assert audit.actor_role == User.Role.DOCTOR
    assert audit.target_type == "share_grant"
    assert audit.target_id == str(grant.pk)


def test_doctor_read_exposes_the_validation_mention(
    doctor_client, doctor: DoctorProfile, patient
) -> None:
    """The doctor sees who declared or validated each entry."""
    add_entry(patient, MedicalEntry.EntryType.HISTORY, {"note": "fictitious-declared"})
    bind_share(patient, doctor, ShareGrant.Scope.READ_WRITE)
    doctor_client.post(entries_url(patient), data=WRITE_ENTRY, content_type="application/json")

    response = doctor_client.get(entries_url(patient))

    assert response.status_code == 200
    statuses = {entry["validation_status"] for entry in response.json()}
    assert statuses == {
        MedicalEntry.Validation.DECLARED,
        MedicalEntry.Validation.VALIDATED,
    }


def test_read_only_share_refuses_write(doctor_client, doctor: DoctorProfile, patient) -> None:
    """A read-only share never allows adding an entry."""
    bind_share(patient, doctor, ShareGrant.Scope.READ)

    response = doctor_client.post(
        entries_url(patient), data=WRITE_ENTRY, content_type="application/json"
    )

    assert response.status_code == 404
    assert "fictitious-pollen" not in response.content.decode()
    assert MedicalEntry.objects.filter(patient=patient).count() == 0
    assert AuditLog.objects.filter(action="doctor.access.denied").exists()


def test_write_without_share_is_not_found(doctor_client, patient) -> None:
    """No share means no write, with a generic refusal."""
    response = doctor_client.post(
        entries_url(patient), data=WRITE_ENTRY, content_type="application/json"
    )

    assert response.status_code == 404
    assert MedicalEntry.objects.filter(patient=patient).count() == 0


def test_emergency_access_is_read_only(doctor_client, doctor: DoctorProfile, patient) -> None:
    """Break-glass access never allows writing an entry."""
    card = get_or_create_card(patient)
    create_emergency_access(
        doctor,
        patient,
        reason=EmergencyAccess.Reason.ACCIDENT,
        comment="fictitious justification",
    )

    response = doctor_client.post(
        entries_url(patient), data=WRITE_ENTRY, content_type="application/json"
    )

    assert card.pk is not None
    assert response.status_code == 404
    assert MedicalEntry.objects.filter(patient=patient).count() == 0


def test_revoked_share_refuses_write(doctor_client, doctor: DoctorProfile, patient) -> None:
    """Revocation cuts write access immediately."""
    grant = bind_share(patient, doctor, ShareGrant.Scope.READ_WRITE)
    revoke_share_grant(patient.user, grant)

    response = doctor_client.post(
        entries_url(patient), data=WRITE_ENTRY, content_type="application/json"
    )

    assert response.status_code == 404
    assert MedicalEntry.objects.filter(patient=patient).count() == 0


def test_expired_share_refuses_write(doctor_client, doctor: DoctorProfile, patient) -> None:
    """An expired share no longer allows writing."""
    grant = bind_share(patient, doctor, ShareGrant.Scope.READ_WRITE)
    ShareGrant.objects.filter(pk=grant.pk).update(expires_at=timezone.now() - timedelta(minutes=1))

    response = doctor_client.post(
        entries_url(patient), data=WRITE_ENTRY, content_type="application/json"
    )

    assert response.status_code == 404
    assert MedicalEntry.objects.filter(patient=patient).count() == 0


def test_another_doctor_cannot_write_a_bound_share(
    doctor_client, other_doctor: DoctorProfile, patient
) -> None:
    """A read-write share binds to the doctor who redeemed it."""
    bind_share(patient, other_doctor, ShareGrant.Scope.READ_WRITE)

    response = doctor_client.post(
        entries_url(patient), data=WRITE_ENTRY, content_type="application/json"
    )

    assert response.status_code == 404
    assert MedicalEntry.objects.filter(patient=patient).count() == 0


def test_suspended_hospital_refuses_write(doctor_client, doctor: DoctorProfile, patient) -> None:
    """A doctor of a suspended hospital can no longer write."""
    bind_share(patient, doctor, ShareGrant.Scope.READ_WRITE)
    doctor.hospital.status = Hospital.Status.SUSPENDED
    doctor.hospital.save(update_fields=["status"])

    response = doctor_client.post(
        entries_url(patient), data=WRITE_ENTRY, content_type="application/json"
    )

    assert response.status_code == 403
    assert MedicalEntry.objects.filter(patient=patient).count() == 0


def test_invalid_payload_is_refused(doctor_client, doctor: DoctorProfile, patient) -> None:
    """Strict input validation applies to doctor writes too."""
    bind_share(patient, doctor, ShareGrant.Scope.READ_WRITE)

    response = doctor_client.post(
        entries_url(patient),
        data={"entry_type": "allergy", "payload": ["not", "an", "object"]},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert MedicalEntry.objects.filter(patient=patient).count() == 0


def test_patient_and_anonymous_cannot_write(client, patient) -> None:
    """Only doctors reach the write endpoint."""
    assert client.post(
        entries_url(patient), data=WRITE_ENTRY, content_type="application/json"
    ).status_code in {401, 403}

    client.force_login(patient.user)
    assert (
        client.post(
            entries_url(patient), data=WRITE_ENTRY, content_type="application/json"
        ).status_code
        == 403
    )


def test_audit_failure_prevents_write(
    doctor_client, doctor: DoctorProfile, patient, monkeypatch
) -> None:
    """No entry is stored when the access cannot be journalised."""
    bind_share(patient, doctor, ShareGrant.Scope.READ_WRITE)

    def refuse(*args, **kwargs):
        raise AuditUnavailable()

    monkeypatch.setattr("apps.access.api.record_access", refuse)

    response = doctor_client.post(
        entries_url(patient), data=WRITE_ENTRY, content_type="application/json"
    )

    assert response.status_code == 503
    assert MedicalEntry.objects.filter(patient=patient).count() == 0
