"""Tests for super administrator supervision (ADM-02)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.access.models import EmergencyAccess, ShareGrant
from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.audit.services import record_event
from apps.hospitals.models import DoctorProfile, Hospital
from apps.patients.models import PatientProfile

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
LOG_URL = "super-audit"
VERIFY_URL = "super-audit-verify"
STATS_URL = "super-stats"


@pytest.fixture
def super_admin() -> User:
    """Return a persisted super administrator."""
    return User.objects.create_user(
        username="fictitious-supervision-admin",
        password=PASSWORD,
        role=User.Role.SUPER_ADMIN,
    )


@pytest.fixture
def auth_client(client, super_admin: User):
    """Return a client logged in as the super administrator."""
    client.force_login(super_admin)
    return client


@pytest.fixture
def doctor_user() -> User:
    """Return a doctor account."""
    return User.objects.create_user(
        username="fictitious-supervision-doctor",
        password=PASSWORD,
        role=User.Role.DOCTOR,
    )


@pytest.fixture
def patient_user() -> User:
    """Return a patient account."""
    return User.objects.create_user(
        username="fictitious-supervision-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


def test_global_log_is_visible_and_self_audited(auth_client, super_admin, doctor_user) -> None:
    """The super administrator reads every entry, and the read is logged."""
    record_event(doctor_user, "emergency.started", target_type="patient", target_id="7")
    record_event(doctor_user, "doctor.share.read", target_type="share_grant", target_id="3")

    response = auth_client.get(reverse(LOG_URL))

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 3
    assert body["results"][0]["action"] == "admin.audit.read"
    assert body["results"][0]["actor_id"] == super_admin.pk
    actions = {row["action"] for row in body["results"]}
    assert {"emergency.started", "doctor.share.read"} <= actions
    assert "metadata" not in body["results"][0]


def test_log_filters_by_action_prefix(auth_client, super_admin, doctor_user) -> None:
    """An action prefix narrows the chain."""
    record_event(super_admin, "hospital.created", target_type="hospital", target_id="1")
    record_event(doctor_user, "emergency.started", target_type="patient", target_id="7")

    body = auth_client.get(reverse(LOG_URL), {"action": "hospital."}).json()

    assert body["count"] == 1
    assert body["results"][0]["action"] == "hospital.created"


def test_log_filters_by_actor_role(auth_client, super_admin, doctor_user) -> None:
    """An actor role restricts the chain to that population."""
    record_event(super_admin, "hospital.created", target_type="hospital", target_id="1")
    record_event(doctor_user, "emergency.started", target_type="patient", target_id="7")

    body = auth_client.get(reverse(LOG_URL), {"actor_role": User.Role.DOCTOR}).json()

    assert body["count"] == 1
    assert body["results"][0]["actor_id"] == doctor_user.pk


def test_unknown_role_filter_is_refused(auth_client) -> None:
    """An unknown role is a validation error, not an empty page."""
    response = auth_client.get(reverse(LOG_URL), {"actor_role": "intruder"})

    assert response.status_code == 400
    assert not AuditLog.objects.filter(action="admin.audit.read").exists()


def test_log_is_paginated(auth_client, doctor_user) -> None:
    """The global log is paged."""
    for index in range(3):
        record_event(doctor_user, f"test.event.{index}")

    body = auth_client.get(reverse(LOG_URL), {"page_size": 2}).json()

    assert body["count"] == 4
    assert len(body["results"]) == 2
    assert body["next"] is not None


def test_verification_reports_a_valid_chain(auth_client, doctor_user) -> None:
    """An untouched chain verifies and the check is journalled."""
    record_event(doctor_user, "emergency.started", target_type="patient", target_id="7")

    response = auth_client.get(reverse(VERIFY_URL))

    assert response.status_code == 200
    assert response.json() == {"valid": True, "breach": None}
    assert AuditLog.objects.filter(action="admin.audit.verified").exists()


def test_verification_detects_tampering(auth_client, doctor_user) -> None:
    """A forged entry breaks the chain and is located."""
    entry = record_event(
        doctor_user,
        "emergency.started",
        target_type="patient",
        target_id="7",
        metadata={"reason": "fictitious"},
    )
    forged = AuditLog.objects.create(
        created_at=timezone.now(),
        actor_id=doctor_user.pk,
        actor_role=User.Role.DOCTOR,
        action="emergency.ended",
        prev_hash=entry.entry_hash,
        entry_hash="f" * 64,
    )

    response = auth_client.get(reverse(VERIFY_URL))

    body = response.json()
    assert response.status_code == 200
    assert body["valid"] is False
    assert body["breach"] == {
        "entry_id": forged.pk,
        "reason": "entry_hash_mismatch",
    }


def test_stats_are_anonymous_aggregates(auth_client, patient_user, doctor_user) -> None:
    """Counters are aggregated, with no identity in the payload."""
    hospital_active = Hospital.objects.create(
        name="Fictitious Supervision Active",
        status=Hospital.Status.ACTIVE,
    )
    Hospital.objects.create(
        name="Fictitious Supervision Pending",
        status=Hospital.Status.PENDING,
    )
    User.objects.create_user(
        username="fictitious-supervision-hospital-admin",
        password=PASSWORD,
        role=User.Role.HOSPITAL_ADMIN,
    )
    doctor = DoctorProfile.objects.create(user=doctor_user, hospital=hospital_active)
    patient = PatientProfile.objects.create(
        user=patient_user,
        wrapped_data_key="v1:fictitious",
    )

    recent = EmergencyAccess.objects.create(
        doctor=doctor,
        patient=patient,
        reason=EmergencyAccess.Reason.UNCONSCIOUS,
        expires_at=timezone.now() + timedelta(minutes=60),
        ended_at=timezone.now(),
    )
    old = EmergencyAccess.objects.create(
        doctor=doctor,
        patient=patient,
        reason=EmergencyAccess.Reason.ACCIDENT,
        expires_at=timezone.now() + timedelta(minutes=60),
        ended_at=timezone.now(),
    )
    EmergencyAccess.objects.filter(pk=old.pk).update(started_at=timezone.now() - timedelta(days=40))
    assert recent.pk

    ShareGrant.objects.create(
        patient=patient,
        code_hash="fictitious-active-hash",
        expires_at=timezone.now() + timedelta(minutes=15),
    )
    ShareGrant.objects.create(
        patient=patient,
        code_hash="fictitious-expired-hash",
        expires_at=timezone.now() - timedelta(minutes=15),
    )
    ShareGrant.objects.create(
        patient=patient,
        code_hash="fictitious-revoked-hash",
        expires_at=timezone.now() + timedelta(minutes=15),
        revoked_at=timezone.now(),
    )

    response = auth_client.get(reverse(STATS_URL))

    assert response.status_code == 200
    body = response.json()
    assert body["window_days"] == 30
    assert body["users"] == {
        "patient": 1,
        "doctor": 1,
        "hospital_admin": 1,
        "super_admin": 1,
    }
    assert body["patient_profiles"] == 1
    assert body["hospitals"] == {"pending": 1, "active": 1, "suspended": 0}
    assert body["emergency_accesses"] == 1
    assert body["active_shares"] == 1
    assert body["audit_entries"] >= 1

    rendered = str(body)
    assert "fictitious-supervision-patient" not in rendered
    assert "fictitious-supervision-doctor" not in rendered
    assert "Fictitious Supervision Active" not in rendered


def test_supervision_endpoints_are_reserved_to_the_super_admin(
    client, patient_user, doctor_user
) -> None:
    """Patients, doctors, hospital administrators and anonymous callers are refused."""
    hospital_admin = User.objects.create_user(
        username="fictitious-supervision-refused",
        password=PASSWORD,
        role=User.Role.HOSPITAL_ADMIN,
    )

    for user in (patient_user, doctor_user, hospital_admin):
        client.force_login(user)
        for url in (LOG_URL, VERIFY_URL, STATS_URL):
            assert client.get(reverse(url)).status_code == 403

    client.logout()
    for url in (LOG_URL, VERIFY_URL, STATS_URL):
        assert client.get(reverse(url)).status_code in {401, 403}
