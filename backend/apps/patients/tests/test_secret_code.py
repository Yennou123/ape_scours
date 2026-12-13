"""Tests for the file secret code (AUTH-03)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.auth.hashers import identify_hasher

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.patients.models import PatientProfile
from apps.patients.services import (
    SECRET_CODE_MAX_ATTEMPTS,
    SecretCodeError,
    SecretCodeLocked,
    get_or_create_profile,
    set_secret_code,
    validate_secret_code,
    verify_secret_code,
)

pytestmark = pytest.mark.django_db

PASSWORDS = "fictitious-password-for-tests"
SECRET = "123456"


@pytest.fixture
def profile() -> PatientProfile:
    """Return the profile of a fictitious patient."""
    user = User.objects.create_user(
        username="fictitious-secret-user",
        password=PASSWORDS,
        role=User.Role.PATIENT,
    )
    return get_or_create_profile(user)


def test_validate_accepts_six_to_twelve_digits() -> None:
    """Boundary lengths are accepted."""
    validate_secret_code("123456")
    validate_secret_code("123456789012")


@pytest.mark.parametrize("code", ["", "12345", "1234567890123", "12a456", "12 456"])
def test_validate_refuses_invalid_codes(code: str) -> None:
    """Too short, too long or non-digit codes are refused."""
    with pytest.raises(SecretCodeError):
        validate_secret_code(code)


def test_set_stores_an_argon2_hash(profile: PatientProfile) -> None:
    """The code is hashed, never stored in clear."""
    set_secret_code(profile, SECRET)

    profile.refresh_from_db()
    assert profile.secret_code_hash
    assert SECRET not in profile.secret_code_hash
    assert identify_hasher(profile.secret_code_hash).algorithm == "argon2"
    assert profile.secret_code_failed_attempts == 0
    assert AuditLog.objects.filter(action="secret_code.set").exists()


def test_verify_accepts_the_right_code(profile: PatientProfile) -> None:
    """The correct code unlocks the file."""
    set_secret_code(profile, SECRET)

    assert verify_secret_code(profile, SECRET) is True


def test_verify_refuses_a_wrong_code(profile: PatientProfile) -> None:
    """A wrong code is refused and counted."""
    set_secret_code(profile, SECRET)

    assert verify_secret_code(profile, "654321") is False

    profile.refresh_from_db()
    assert profile.secret_code_failed_attempts == 1
    assert AuditLog.objects.filter(action="secret_code.failed").exists()


def test_verify_without_a_code_is_refused(profile: PatientProfile) -> None:
    """No code set means no verification."""
    with pytest.raises(SecretCodeError):
        verify_secret_code(profile, SECRET)


def test_five_failures_lock_the_code(profile: PatientProfile) -> None:
    """The code locks after five failures and refuses even the right code."""
    set_secret_code(profile, SECRET)

    for _ in range(SECRET_CODE_MAX_ATTEMPTS):
        assert verify_secret_code(profile, "654321") is False

    profile.refresh_from_db()
    assert profile.secret_code_locked_until is not None

    with pytest.raises(SecretCodeLocked):
        verify_secret_code(profile, SECRET)


def test_expired_lock_opens_a_new_window(profile: PatientProfile) -> None:
    """Once the lock expires, a fresh attempt window starts."""
    set_secret_code(profile, SECRET)
    for _ in range(SECRET_CODE_MAX_ATTEMPTS):
        verify_secret_code(profile, "654321")

    PatientProfile.objects.filter(pk=profile.pk).update(
        secret_code_locked_until=profile.secret_code_locked_until - timedelta(minutes=30)
    )
    profile.refresh_from_db()

    assert verify_secret_code(profile, SECRET) is True
    profile.refresh_from_db()
    assert profile.secret_code_failed_attempts == 0
    assert profile.secret_code_locked_until is None


def test_change_requires_the_current_code(profile: PatientProfile) -> None:
    """A new code cannot be set without the current one."""
    set_secret_code(profile, SECRET)

    with pytest.raises(SecretCodeError):
        set_secret_code(profile, "654321", current_code="000000")

    assert verify_secret_code(profile, SECRET) is True
    assert verify_secret_code(profile, "654321") is False


def test_change_with_the_current_code(profile: PatientProfile) -> None:
    """The current code allows setting a new one."""
    set_secret_code(profile, SECRET)
    set_secret_code(profile, "654321", current_code=SECRET)

    assert verify_secret_code(profile, "654321") is True
