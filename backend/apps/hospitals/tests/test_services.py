"""Tests for the hospital and doctor lifecycle services."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.auth.hashers import identify_hasher
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.hospitals.models import ACTIVATION_CODE_TTL, ActivationCode, Hospital
from apps.hospitals.services import (
    ActivationError,
    HospitalNotActive,
    activate_account,
    activate_doctor,
    activate_hospital_admin,
    create_hospital,
    deactivate_doctor,
    register_doctor,
    register_hospital_admin,
    set_hospital_status,
)

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"


@pytest.fixture
def super_admin() -> User:
    """Return a persisted super administrator."""
    return User.objects.create_user(
        username="fictitious-super-admin",
        password=PASSWORD,
        role=User.Role.SUPER_ADMIN,
    )


@pytest.fixture
def hospital_admin() -> User:
    """Return a persisted hospital administrator."""
    return User.objects.create_user(
        username="fictitious-hospital-admin",
        password=PASSWORD,
        role=User.Role.HOSPITAL_ADMIN,
    )


@pytest.fixture
def hospital(super_admin: User) -> Hospital:
    """Return an active hospital."""
    created = create_hospital(super_admin, "Fictitious Hospital")
    return set_hospital_status(super_admin, created, Hospital.Status.ACTIVE)


def register(hospital: Hospital, admin: User, username: str = "fictitious-doctor"):
    """Register a doctor and return the profile and its raw code."""
    return register_doctor(admin, hospital, username=username, email=f"{username}@example.test")


def test_create_hospital_is_pending_and_journalised(super_admin: User) -> None:
    """A new hospital is pending and its creation is journalised."""
    hospital = create_hospital(super_admin, "Fictitious Hospital")

    assert hospital.status == Hospital.Status.PENDING
    log = AuditLog.objects.get()
    assert log.action == "hospital.created"
    assert log.actor_id == super_admin.pk


def test_set_hospital_status_journalises(super_admin: User, hospital: Hospital) -> None:
    """Activating or suspending a hospital is journalised."""
    set_hospital_status(super_admin, hospital, Hospital.Status.SUSPENDED)

    assert hospital.status == Hospital.Status.SUSPENDED
    assert AuditLog.objects.filter(action="hospital.suspended").exists()


def test_unknown_hospital_status_is_refused(super_admin: User, hospital: Hospital) -> None:
    """Only declared statuses are accepted."""
    with pytest.raises(ValueError, match="Unknown hospital status"):
        set_hospital_status(super_admin, hospital, "intruder")


def test_register_doctor_creates_an_inactive_account(
    hospital: Hospital, hospital_admin: User
) -> None:
    """A registered doctor cannot sign in before activation."""
    profile, raw_code = register(hospital, hospital_admin)

    user = profile.user
    assert user.role == User.Role.DOCTOR
    assert user.is_active is False
    assert user.has_usable_password() is False

    activation = ActivationCode.objects.get(doctor=profile)
    assert identify_hasher(activation.code_hash).algorithm == "argon2"
    assert raw_code not in activation.code_hash
    assert activation.created_by_id == hospital_admin.pk
    assert activation.is_usable is True
    assert activation.expires_at <= timezone.now() + ACTIVATION_CODE_TTL
    assert AuditLog.objects.filter(action="doctor.registered").exists()


def test_register_requires_an_active_hospital(super_admin: User, hospital_admin: User) -> None:
    """A pending hospital cannot register doctors."""
    pending = create_hospital(super_admin, "Fictitious Pending Hospital")

    with pytest.raises(HospitalNotActive):
        register(pending, hospital_admin)

    assert User.objects.filter(role=User.Role.DOCTOR).count() == 0


def test_activate_doctor_consumes_the_code(hospital: Hospital, hospital_admin: User) -> None:
    """A valid code activates the account exactly once."""
    profile, raw_code = register(hospital, hospital_admin)

    activated = activate_doctor(raw_code, PASSWORD)

    activated.user.refresh_from_db()
    assert activated.pk == profile.pk
    assert activated.user.is_active is True
    assert activated.user.check_password(PASSWORD) is True

    activation = ActivationCode.objects.get(doctor=profile)
    assert activation.used_at is not None
    assert activation.is_usable is False
    assert AuditLog.objects.filter(action="doctor.activated").exists()


def test_code_cannot_be_reused(hospital: Hospital, hospital_admin: User) -> None:
    """A consumed code is refused."""
    _, raw_code = register(hospital, hospital_admin)
    activate_doctor(raw_code, PASSWORD)

    with pytest.raises(ActivationError):
        activate_doctor(raw_code, PASSWORD)


def test_wrong_code_is_refused(hospital: Hospital, hospital_admin: User) -> None:
    """An unknown code is refused with a generic error."""
    register(hospital, hospital_admin)

    with pytest.raises(ActivationError):
        activate_doctor("ZZZZ-ZZZZ-ZZZZ", PASSWORD)


def test_lowercase_code_is_accepted(hospital: Hospital, hospital_admin: User) -> None:
    """Codes are case-insensitive."""
    _, raw_code = register(hospital, hospital_admin)

    profile = activate_doctor(raw_code.lower(), PASSWORD)

    assert profile.user.is_active is True


def test_expired_code_is_refused(hospital: Hospital, hospital_admin: User) -> None:
    """An expired code cannot activate an account."""
    profile, raw_code = register(hospital, hospital_admin)
    ActivationCode.objects.filter(doctor=profile).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )

    with pytest.raises(ActivationError):
        activate_doctor(raw_code, PASSWORD)


def test_suspended_hospital_blocks_activation(
    hospital: Hospital,
    hospital_admin: User,
    super_admin: User,
) -> None:
    """A doctor cannot activate once the hospital is suspended."""
    profile, raw_code = register(hospital, hospital_admin)
    set_hospital_status(super_admin, hospital, Hospital.Status.SUSPENDED)

    with pytest.raises(HospitalNotActive):
        activate_doctor(raw_code, PASSWORD)

    profile.user.refresh_from_db()
    assert profile.user.is_active is False
    assert ActivationCode.objects.get(doctor=profile).used_at is None


def test_weak_password_is_refused(hospital: Hospital, hospital_admin: User) -> None:
    """Password policy is enforced and the code stays unused."""
    profile, raw_code = register(hospital, hospital_admin)

    with pytest.raises(ValidationError):
        activate_doctor(raw_code, "123456")

    assert ActivationCode.objects.get(doctor=profile).used_at is None
    profile.user.refresh_from_db()
    assert profile.user.is_active is False


def test_deactivate_doctor_invalidates_sessions(hospital: Hospital, hospital_admin: User) -> None:
    """Deactivation disables the account and changes the session auth hash."""
    profile, raw_code = register(hospital, hospital_admin)
    activate_doctor(raw_code, PASSWORD)
    profile.user.refresh_from_db()
    previous_hash = profile.user.get_session_auth_hash()

    deactivate_doctor(hospital_admin, profile)

    user = User.objects.get(pk=profile.user_id)
    assert user.is_active is False
    assert user.has_usable_password() is False
    assert user.get_session_auth_hash() != previous_hash
    assert AuditLog.objects.filter(action="doctor.deactivated").exists()


def test_failed_audit_rolls_back_hospital_creation(super_admin: User, monkeypatch) -> None:
    """A hospital is not created when the attempt cannot be journalised."""
    monkeypatch.setattr("apps.hospitals.services.record_event", explode)

    with pytest.raises(RuntimeError):
        create_hospital(super_admin, "Fictitious Rollback Hospital")

    assert Hospital.objects.count() == 0


def test_failed_audit_rolls_back_status_change(
    super_admin: User, hospital: Hospital, monkeypatch
) -> None:
    """A status change is reverted when it cannot be journalised."""
    monkeypatch.setattr("apps.hospitals.services.record_event", explode)

    with pytest.raises(RuntimeError):
        set_hospital_status(super_admin, hospital, Hospital.Status.SUSPENDED)

    hospital.refresh_from_db()
    assert hospital.status == Hospital.Status.ACTIVE


def explode(*args, **kwargs) -> None:
    """Stand-in for a failing audit write."""
    raise RuntimeError("audit store unavailable")


def test_register_hospital_admin_creates_an_inactive_account(
    hospital: Hospital, super_admin: User
) -> None:
    """A new administrator cannot sign in before activation."""
    profile, raw_code = register_hospital_admin(
        super_admin,
        hospital,
        username="fictitious-admin-to-activate",
        email="fictitious-admin@example.test",
    )

    assert profile.user.role == User.Role.HOSPITAL_ADMIN
    assert profile.user.is_active is False
    assert profile.user.has_usable_password() is False
    assert profile.hospital == hospital

    activation = ActivationCode.objects.get(hospital_admin=profile)
    assert activation.purpose == ActivationCode.Purpose.HOSPITAL_ADMIN
    assert raw_code not in activation.code_hash
    assert activation.is_usable is True
    assert AuditLog.objects.filter(action="hospital_admin.registered").exists()


def test_register_hospital_admin_requires_an_active_hospital(
    super_admin: User,
) -> None:
    """A pending hospital cannot receive an administrator."""
    pending = create_hospital(super_admin, "Fictitious Pending Hospital")

    with pytest.raises(HospitalNotActive):
        register_hospital_admin(super_admin, pending, username="fictitious-blocked-admin")

    assert User.objects.filter(role=User.Role.HOSPITAL_ADMIN).count() == 0


def test_activate_hospital_admin_consumes_the_code(hospital: Hospital, super_admin: User) -> None:
    """An administrator code activates the account exactly once."""
    profile, raw_code = register_hospital_admin(
        super_admin,
        hospital,
        username="fictitious-activated-admin",
    )

    activated = activate_hospital_admin(raw_code, PASSWORD)

    activated.user.refresh_from_db()
    assert activated.pk == profile.pk
    assert activated.user.is_active is True
    assert activated.user.check_password(PASSWORD) is True
    assert ActivationCode.objects.get(hospital_admin=profile).used_at is not None
    assert AuditLog.objects.filter(action="hospital_admin.activated").exists()


def test_doctor_code_cannot_activate_a_hospital_admin(
    hospital: Hospital, hospital_admin: User
) -> None:
    """A doctor code submitted to the administrator flow is refused, unconsumed."""
    profile, raw_code = register(hospital, hospital_admin)

    with pytest.raises(ActivationError):
        activate_hospital_admin(raw_code, PASSWORD)

    assert ActivationCode.objects.get(doctor=profile).used_at is None


def test_admin_code_cannot_activate_a_doctor(hospital: Hospital, super_admin: User) -> None:
    """An administrator code is refused by the doctor flow, unconsumed."""
    admin_profile, raw_code = register_hospital_admin(
        super_admin,
        hospital,
        username="fictitious-cross-admin",
    )

    with pytest.raises(ActivationError):
        activate_doctor(raw_code, PASSWORD)

    assert ActivationCode.objects.get(hospital_admin=admin_profile).used_at is None


def test_activate_account_returns_the_role(
    hospital: Hospital, hospital_admin: User, super_admin: User
) -> None:
    """The generic activation tells which account it enabled."""
    _, doctor_code = register(hospital, hospital_admin)
    _, admin_code = register_hospital_admin(
        super_admin,
        hospital,
        username="fictitious-generic-admin",
    )

    assert activate_account(doctor_code, PASSWORD) == ActivationCode.Purpose.DOCTOR
    assert activate_account(admin_code, PASSWORD) == ActivationCode.Purpose.HOSPITAL_ADMIN
