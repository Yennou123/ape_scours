"""Tests for consented share grants."""

from __future__ import annotations

from datetime import timedelta

import pytest
from apps.access.models import DEFAULT_SHARE_TTL, ShareGrant
from apps.access.services import (
    MAX_SHARE_TTL,
    ShareError,
    create_share_grant,
    redeem_share_grant,
    revoke_share_grant,
)
from apps.audit.models import AuditLog
from apps.hospitals.models import DoctorProfile
from apps.patients.models import PatientProfile
from django.contrib.auth.hashers import identify_hasher
from django.utils import timezone

pytestmark = pytest.mark.django_db


def test_share_is_created_for_fifteen_minutes(
    patient_profile: PatientProfile,
) -> None:
    """By default a share lasts fifteen minutes and is read only."""
    grant, raw_code = create_share_grant(patient_profile, scope=ShareGrant.Scope.READ)

    assert grant.scope == ShareGrant.Scope.READ
    assert grant.allows_write is False
    assert grant.is_usable is True
    assert grant.expires_at <= timezone.now() + DEFAULT_SHARE_TTL
    assert raw_code.count("-") == 2
    assert raw_code not in grant.code_hash


def test_share_code_is_argon2_hashed(patient_profile: PatientProfile) -> None:
    """The code is never stored in clear."""
    grant, raw_code = create_share_grant(patient_profile, scope=ShareGrant.Scope.READ)

    assert identify_hasher(grant.code_hash).algorithm == "argon2"
    assert grant.check_code(raw_code.lower()) is True
    assert grant.check_code("ZZZZ-ZZZZ-ZZZZ") is False


def test_share_creation_is_journalised(patient_profile: PatientProfile) -> None:
    """Creating a share leaves a trace."""
    create_share_grant(patient_profile, scope=ShareGrant.Scope.READ)

    log = AuditLog.objects.get()
    assert log.action == "share.created"
    assert log.actor_id == patient_profile.user_id


def test_share_can_grant_write_access(patient_profile: PatientProfile) -> None:
    """A write share allows the doctor to add entries."""
    grant, _ = create_share_grant(patient_profile, scope=ShareGrant.Scope.READ_WRITE)

    assert grant.allows_write is True


@pytest.mark.parametrize(
    "ttl", [timedelta(0), timedelta(seconds=-1), MAX_SHARE_TTL + timedelta(seconds=1)]
)
def test_invalid_lifetime_is_refused(patient_profile: PatientProfile, ttl) -> None:
    """A share lifetime must be positive and bounded."""
    with pytest.raises(ValueError, match="Invalid share lifetime"):
        create_share_grant(patient_profile, scope=ShareGrant.Scope.READ, ttl=ttl)

    assert ShareGrant.objects.count() == 0


def test_unknown_scope_is_refused(patient_profile: PatientProfile) -> None:
    """Only declared scopes are accepted."""
    with pytest.raises(ValueError, match="Unknown share scope"):
        create_share_grant(patient_profile, scope="intruder")

    assert ShareGrant.objects.count() == 0


def test_redeeming_binds_the_doctor(patient_profile: PatientProfile, doctor: DoctorProfile) -> None:
    """The first doctor presenting the code binds the share."""
    grant, raw_code = create_share_grant(patient_profile, scope=ShareGrant.Scope.READ)

    redeemed = redeem_share_grant(raw_code, doctor)

    assert redeemed.pk == grant.pk
    assert redeemed.doctor_id == doctor.pk
    assert redeemed.redeemed_at is not None
    assert AuditLog.objects.filter(action="share.redeemed").exists()


def test_second_doctor_cannot_redeem_the_same_code(
    patient_profile: PatientProfile,
    doctor: DoctorProfile,
    other_doctor: DoctorProfile,
) -> None:
    """A share code handed over to one doctor is refused for another."""
    _, raw_code = create_share_grant(patient_profile, scope=ShareGrant.Scope.READ)
    redeem_share_grant(raw_code, doctor)

    with pytest.raises(ShareError):
        redeem_share_grant(raw_code, other_doctor)


def test_same_doctor_can_redeem_again_before_expiry(
    patient_profile: PatientProfile, doctor: DoctorProfile
) -> None:
    """The bound doctor keeps access during the share window."""
    _, raw_code = create_share_grant(patient_profile, scope=ShareGrant.Scope.READ)
    redeem_share_grant(raw_code, doctor)

    again = redeem_share_grant(raw_code, doctor)

    assert again.doctor_id == doctor.pk
    assert AuditLog.objects.filter(action="share.redeemed").count() == 2


def test_expired_share_is_refused(patient_profile: PatientProfile, doctor: DoctorProfile) -> None:
    """An expired share cannot be redeemed."""
    grant, raw_code = create_share_grant(patient_profile, scope=ShareGrant.Scope.READ)
    ShareGrant.objects.filter(pk=grant.pk).update(expires_at=timezone.now() - timedelta(minutes=1))

    with pytest.raises(ShareError):
        redeem_share_grant(raw_code, doctor)

    grant.refresh_from_db()
    assert grant.doctor_id is None


def test_revoked_share_is_refused(patient_profile: PatientProfile, doctor: DoctorProfile) -> None:
    """Revocation is immediate."""
    grant, raw_code = create_share_grant(patient_profile, scope=ShareGrant.Scope.READ)
    revoke_share_grant(patient_profile.user, grant)

    with pytest.raises(ShareError):
        redeem_share_grant(raw_code, doctor)

    assert AuditLog.objects.filter(action="share.revoked").exists()


def test_only_the_owner_can_revoke(
    patient_profile: PatientProfile, other_patient_profile: PatientProfile
) -> None:
    """Another patient cannot revoke a share."""
    grant, _ = create_share_grant(patient_profile, scope=ShareGrant.Scope.READ)

    with pytest.raises(ShareError, match="Not the owner"):
        revoke_share_grant(other_patient_profile.user, grant)

    grant.refresh_from_db()
    assert grant.revoked_at is None


def test_revocation_is_idempotent(patient_profile: PatientProfile) -> None:
    """Revoking twice keeps the first date and journals once."""
    grant, _ = create_share_grant(patient_profile, scope=ShareGrant.Scope.READ)
    revoke_share_grant(patient_profile.user, grant)
    first = grant.revoked_at

    revoke_share_grant(patient_profile.user, grant)

    grant.refresh_from_db()
    assert grant.revoked_at == first
    assert AuditLog.objects.filter(action="share.revoked").count() == 1


def test_unknown_code_is_generic(patient_profile: PatientProfile, doctor: DoctorProfile) -> None:
    """An unknown code is refused with a generic error."""
    create_share_grant(patient_profile, scope=ShareGrant.Scope.READ)

    with pytest.raises(ShareError, match="Invalid or expired share code"):
        redeem_share_grant("ZZZZ-ZZZZ-ZZZZ", doctor)


def test_failed_audit_rolls_back_creation(patient_profile: PatientProfile, monkeypatch) -> None:
    """A share whose creation cannot be journalised is not stored."""
    monkeypatch.setattr("apps.access.services.record_event", explode)

    with pytest.raises(RuntimeError):
        create_share_grant(patient_profile, scope=ShareGrant.Scope.READ)

    assert ShareGrant.objects.count() == 0


def explode(*args, **kwargs) -> None:
    """Stand-in for a failing audit write."""
    raise RuntimeError("audit store unavailable")
