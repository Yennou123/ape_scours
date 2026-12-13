"""Tests for one-time recovery codes."""

from __future__ import annotations

import pytest
from django.contrib.auth.hashers import identify_hasher

from apps.accounts.models import RecoveryCode, User
from apps.accounts.services import (
    RECOVERY_CODE_COUNT,
    consume_recovery_code,
    generate_recovery_codes,
)
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db


@pytest.fixture
def user() -> User:
    """Return a persisted user."""
    return User.objects.create_user(
        username="fictitious-recovery-user",
        password="fictitious-password-for-tests",
        role=User.Role.PATIENT,
    )


def test_generation_returns_ten_codes(user: User) -> None:
    """Ten distinct codes are returned, all stored as Argon2 hashes."""
    codes = generate_recovery_codes(user)

    assert len(codes) == RECOVERY_CODE_COUNT
    assert len(set(codes)) == RECOVERY_CODE_COUNT
    assert all(code.count("-") == 2 for code in codes)

    stored = RecoveryCode.objects.filter(user=user)
    assert stored.count() == RECOVERY_CODE_COUNT
    for record in stored:
        assert identify_hasher(record.code_hash).algorithm == "argon2"
        assert all(code not in record.code_hash for code in codes)

    assert AuditLog.objects.filter(action="recovery_codes.generated").exists()


def test_regeneration_invalidates_previous_codes(user: User) -> None:
    """A previously printed sheet stops working."""
    old_codes = generate_recovery_codes(user)
    old_code = old_codes[0]

    generate_recovery_codes(user)

    assert consume_recovery_code(user, old_code) is False


def test_a_code_works_exactly_once(user: User) -> None:
    """Consumption marks the code as used."""
    code = generate_recovery_codes(user)[0]

    assert consume_recovery_code(user, code) is True
    assert consume_recovery_code(user, code) is False
    assert RecoveryCode.objects.filter(user=user, used_at__isnull=False).count() == 1
    assert AuditLog.objects.filter(action="recovery_code.used").exists()


def test_codes_are_case_insensitive_and_trimmed(user: User) -> None:
    """Formatting differences are tolerated."""
    code = generate_recovery_codes(user)[0]

    assert consume_recovery_code(user, f"  {code.lower()}  ") is True


def test_unknown_code_is_refused(user: User) -> None:
    """An unknown code is refused."""
    generate_recovery_codes(user)

    assert consume_recovery_code(user, "ZZZZ-ZZZZ-ZZZZ") is False
    assert RecoveryCode.objects.filter(user=user, used_at__isnull=True).count() == 10


def test_another_user_code_is_refused(user: User) -> None:
    """A code belongs to one account only."""
    other = User.objects.create_user(
        username="fictitious-other-recovery-user",
        password="fictitious-password-for-tests",
        role=User.Role.PATIENT,
    )
    other_code = generate_recovery_codes(other)[0]

    assert consume_recovery_code(user, other_code) is False
