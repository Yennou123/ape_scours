"""Tests for break-glass emergency access."""

from __future__ import annotations

from datetime import timedelta

import pytest
from apps.access.models import EMERGENCY_ACCESS_TTL, EmergencyAccess
from apps.access.services import (
    EmergencyAccessError,
    close_emergency_access,
    create_emergency_access,
)
from apps.audit.models import AuditLog
from apps.hospitals.models import DoctorProfile
from apps.patients.models import PatientProfile
from django.db.models import ProtectedError
from django.utils import timezone

pytestmark = pytest.mark.django_db


def open_access(
    doctor: DoctorProfile,
    patient: PatientProfile,
    reason: str = EmergencyAccess.Reason.UNCONSCIOUS,
    comment: str = "fictitious justification",
) -> EmergencyAccess:
    """Open an emergency access with default values."""
    return create_emergency_access(doctor, patient, reason=reason, comment=comment)


def test_access_is_open_for_sixty_minutes(
    doctor: DoctorProfile, patient_profile: PatientProfile
) -> None:
    """An access starts open and expires after the maximum duration."""
    access = open_access(doctor, patient_profile)

    assert access.is_open is True
    assert access.ended_at is None
    assert access.expires_at <= timezone.now() + EMERGENCY_ACCESS_TTL
    assert access.reason == EmergencyAccess.Reason.UNCONSCIOUS
    assert access.comment == "fictitious justification"


def test_access_creation_is_journalised(
    doctor: DoctorProfile, patient_profile: PatientProfile
) -> None:
    """The justification is recorded in the audit log before any read."""
    access = open_access(doctor, patient_profile)

    log = AuditLog.objects.get()
    assert log.action == "emergency.started"
    assert log.actor_id == doctor.user_id
    assert log.actor_role == "doctor"
    assert log.target_id == str(patient_profile.pk)
    assert access.pk is not None


def test_only_one_open_access_per_doctor_and_patient(
    doctor: DoctorProfile, patient_profile: PatientProfile
) -> None:
    """Two simultaneous accesses by the same doctor are refused."""
    open_access(doctor, patient_profile)

    with pytest.raises(EmergencyAccessError):
        open_access(doctor, patient_profile)

    assert EmergencyAccess.objects.count() == 1


def test_closing_allows_a_new_access(
    doctor: DoctorProfile, patient_profile: PatientProfile
) -> None:
    """History is kept, and a closed access unlocks a new one."""
    access = open_access(doctor, patient_profile)

    close_emergency_access(doctor.user, access)
    reopened = open_access(doctor, patient_profile)

    access.refresh_from_db()
    assert access.ended_at is not None
    assert access.is_open is False
    assert reopened.pk != access.pk
    assert EmergencyAccess.objects.count() == 2
    assert AuditLog.objects.filter(action="emergency.ended").exists()


def test_closing_is_idempotent(doctor: DoctorProfile, patient_profile: PatientProfile) -> None:
    """Closing twice keeps the first date and journals once."""
    access = open_access(doctor, patient_profile)
    close_emergency_access(doctor.user, access)
    first = access.ended_at

    close_emergency_access(doctor.user, access)

    access.refresh_from_db()
    assert access.ended_at == first
    assert AuditLog.objects.filter(action="emergency.ended").count() == 1


def test_expired_access_is_not_open(doctor: DoctorProfile, patient_profile: PatientProfile) -> None:
    """An access past its expiry is no longer usable."""
    access = open_access(doctor, patient_profile)
    EmergencyAccess.objects.filter(pk=access.pk).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )

    access.refresh_from_db()
    assert access.is_expired is True
    assert access.is_open is False


def test_unknown_reason_is_refused(doctor: DoctorProfile, patient_profile: PatientProfile) -> None:
    """Only predefined reasons are accepted."""
    with pytest.raises(ValueError, match="Unknown emergency reason"):
        create_emergency_access(
            doctor,
            patient_profile,
            reason="intruder",
            comment="",
        )

    assert EmergencyAccess.objects.count() == 0


def test_comment_is_bounded(doctor: DoctorProfile, patient_profile: PatientProfile) -> None:
    """The free comment cannot be used to store a large payload."""
    with pytest.raises(ValueError, match="comment is too long"):
        create_emergency_access(
            doctor,
            patient_profile,
            reason=EmergencyAccess.Reason.OTHER,
            comment="x" * 501,
        )

    assert EmergencyAccess.objects.count() == 0


def test_failed_audit_rolls_back_the_access(
    doctor: DoctorProfile, patient_profile: PatientProfile, monkeypatch
) -> None:
    """An access that cannot be journalised is not opened."""
    monkeypatch.setattr("apps.access.services.record_event", explode)

    with pytest.raises(RuntimeError):
        open_access(doctor, patient_profile)

    assert EmergencyAccess.objects.count() == 0


def test_access_history_survives_patient_deletion(
    doctor: DoctorProfile, patient_profile: PatientProfile
) -> None:
    """An access is evidence: deleting the patient would lose it."""
    open_access(doctor, patient_profile)

    with pytest.raises(ProtectedError):
        patient_profile.delete()


def explode(*args, **kwargs) -> None:
    """Stand-in for a failing audit write."""
    raise RuntimeError("audit store unavailable")


def test_expired_access_is_closed_and_replaced(
    doctor: DoctorProfile, patient_profile: PatientProfile
) -> None:
    """An expired access is archived when a new one is opened."""
    access = open_access(doctor, patient_profile)
    expired_at = timezone.now() - timedelta(minutes=1)
    EmergencyAccess.objects.filter(pk=access.pk).update(expires_at=expired_at)

    reopened = open_access(doctor, patient_profile)

    access.refresh_from_db()
    assert access.ended_at == access.expires_at
    assert access.is_open is False
    assert reopened.pk != access.pk
