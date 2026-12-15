"""Tests for the doctor's own access history (MED-05)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from apps.access.models import EmergencyAccess, ShareGrant
from apps.access.services import (
    close_emergency_access,
    create_emergency_access,
    create_share_grant,
    redeem_share_grant,
)
from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.hospitals.models import DoctorProfile, Hospital
from apps.patients.models import PatientProfile
from django.urls import reverse
from django.utils import timezone

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
HISTORY_URL = "doctor-access-history"


def open_emergency(doctor: DoctorProfile, patient: PatientProfile) -> EmergencyAccess:
    """Open a break-glass access with default values."""
    return create_emergency_access(
        doctor,
        patient,
        reason=EmergencyAccess.Reason.UNCONSCIOUS,
        comment="fictitious justification",
    )


def redeem_share(doctor: DoctorProfile, patient: PatientProfile) -> ShareGrant:
    """Create and redeem a read-only share for this doctor."""
    grant, raw_code = create_share_grant(
        patient,
        scope=ShareGrant.Scope.READ,
        ttl=timedelta(minutes=15),
    )
    return redeem_share_grant(raw_code, doctor)


def test_history_lists_emergency_and_consented_accesses(
    client, doctor: DoctorProfile, patient_profile: PatientProfile
) -> None:
    """Both access kinds are returned, newest first, without secrets."""
    redeem_share(doctor, patient_profile)
    access = open_emergency(doctor, patient_profile)
    client.force_login(doctor.user)

    response = client.get(reverse(HISTORY_URL))

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 2
    kinds = [entry["kind"] for entry in body["results"]]
    assert kinds[0] == "emergency"
    assert set(kinds) == {"emergency", "share"}

    emergency = body["results"][0]
    assert emergency["id"] == access.pk
    assert emergency["patient_id"] == patient_profile.pk
    assert emergency["reason"] == EmergencyAccess.Reason.UNCONSCIOUS
    assert emergency["active"] is True
    assert "code" not in emergency
    assert "code_hash" not in str(body)


def test_history_excludes_other_doctors(
    client,
    doctor: DoctorProfile,
    other_doctor: DoctorProfile,
    patient_profile: PatientProfile,
) -> None:
    """A doctor never sees a colleague's accesses."""
    open_emergency(other_doctor, patient_profile)
    client.force_login(doctor.user)

    response = client.get(reverse(HISTORY_URL))

    assert response.status_code == 200
    assert response.json()["count"] == 0


def test_unredeemed_shares_are_hidden(
    client, doctor: DoctorProfile, patient_profile: PatientProfile
) -> None:
    """A generated but unused code is not an access."""
    create_share_grant(
        patient_profile,
        scope=ShareGrant.Scope.READ,
        ttl=timedelta(minutes=15),
    )
    client.force_login(doctor.user)

    response = client.get(reverse(HISTORY_URL))

    assert response.json()["count"] == 0


def test_closed_and_expired_accesses_are_inactive(
    client, doctor: DoctorProfile, patient_profile: PatientProfile
) -> None:
    """The history keeps sessions and flags whether they are still open."""
    closed = open_emergency(doctor, patient_profile)
    close_emergency_access(doctor.user, closed)
    other_patient = PatientProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-history-patient",
            password=PASSWORD,
            role=User.Role.PATIENT,
        ),
        wrapped_data_key="v1:fictitious",
    )
    expired = open_emergency(doctor, other_patient)
    EmergencyAccess.objects.filter(pk=expired.pk).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )
    client.force_login(doctor.user)

    response = client.get(reverse(HISTORY_URL))

    assert all(entry["active"] is False for entry in response.json()["results"])


def test_history_is_paginated(
    client, doctor: DoctorProfile, patient_profile: PatientProfile
) -> None:
    """The history is bounded and paged."""
    for _ in range(3):
        access = open_emergency(doctor, patient_profile)
        close_emergency_access(doctor.user, access)
    client.force_login(doctor.user)

    response = client.get(reverse(HISTORY_URL), {"page_size": 2})

    body = response.json()
    assert body["count"] == 3
    assert len(body["results"]) == 2
    assert body["next"] is not None


def test_history_read_is_audited(client, doctor: DoctorProfile) -> None:
    """Consulting one's own history is journalled."""
    client.force_login(doctor.user)

    assert client.get(reverse(HISTORY_URL)).status_code == 200

    entry = AuditLog.objects.get(action="doctor.history.read")
    assert entry.actor_id == doctor.user_id
    assert entry.actor_role == User.Role.DOCTOR


def test_history_is_reserved_to_doctors(client, patient_profile: PatientProfile) -> None:
    """Patients, hospital administrators and anonymous callers are refused."""
    hospital_admin = User.objects.create_user(
        username="fictitious-history-admin",
        password=PASSWORD,
        role=User.Role.HOSPITAL_ADMIN,
    )

    client.force_login(patient_profile.user)
    assert client.get(reverse(HISTORY_URL)).status_code == 403

    client.force_login(hospital_admin)
    assert client.get(reverse(HISTORY_URL)).status_code == 403

    client.logout()
    assert client.get(reverse(HISTORY_URL)).status_code in {401, 403}


def test_doctor_with_a_suspended_hospital_is_refused(client, doctor: DoctorProfile) -> None:
    """A suspended hospital cuts its doctors' access."""
    Hospital.objects.filter(pk=doctor.hospital_id).update(status=Hospital.Status.SUSPENDED)
    client.force_login(doctor.user)

    assert client.get(reverse(HISTORY_URL)).status_code == 403
