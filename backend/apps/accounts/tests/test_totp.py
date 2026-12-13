"""Tests for the TOTP second factor."""

from __future__ import annotations

import time

import pyotp
import pytest

from apps.accounts.models import TOTPDevice, User
from apps.accounts.services import (
    TOTP_INTERVAL,
    TotpError,
    confirm_totp,
    setup_totp,
    verify_totp,
)
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db


@pytest.fixture
def user() -> User:
    """Return a persisted user."""
    return User.objects.create_user(
        username="fictitious-totp-user",
        password="fictitious-password-for-tests",
        role=User.Role.PATIENT,
    )


def step(offset: int = 0) -> int:
    """Return the TOTP step, shifted by ``offset``."""
    return int(time.time()) // TOTP_INTERVAL + offset


def code_at(secret: str, offset: int = 0) -> str:
    """Return the code for a given step."""
    return pyotp.TOTP(secret, interval=TOTP_INTERVAL).generate_otp(step(offset))


def test_setup_returns_an_encrypted_secret(user: User) -> None:
    """The secret is stored encrypted and returned only once."""
    device, secret = setup_totp(user)

    assert device.secret.startswith("v1:")
    assert secret not in device.secret
    assert device.get_secret() == secret
    assert device.is_confirmed is False
    assert AuditLog.objects.filter(action="totp.setup").exists()


def test_setup_resets_a_previous_device(user: User) -> None:
    """Re-registering replaces the secret and un-confirms the device."""
    device, secret = setup_totp(user)
    confirm_totp(user, code_at(secret))

    again, new_secret = setup_totp(user)

    again.refresh_from_db()
    assert again.pk == device.pk
    assert again.secret != device.secret or new_secret != secret
    assert again.is_confirmed is False


def test_confirm_requires_a_valid_code(user: User) -> None:
    """The first valid code confirms the device."""
    device, secret = setup_totp(user)

    confirmed = confirm_totp(user, code_at(secret))

    assert confirmed.confirmed_at is not None
    assert TOTPDevice.objects.filter(user=user, confirmed_at__isnull=False).exists()
    assert AuditLog.objects.filter(action="totp.confirmed").exists()


def test_wrong_code_is_refused(user: User) -> None:
    """An invalid code leaves the device unconfirmed."""
    _, _ = setup_totp(user)

    with pytest.raises(TotpError):
        confirm_totp(user, "1")

    assert TOTPDevice.objects.get(user=user).confirmed_at is None


def test_confirmed_device_accepts_the_next_code(user: User) -> None:
    """A confirmed device verifies a fresh code."""
    _, secret = setup_totp(user)
    confirm_totp(user, code_at(secret))

    assert verify_totp(user, code_at(secret, 1)) is True
    assert AuditLog.objects.filter(action="totp.verified").exists()


def test_replay_is_refused(user: User) -> None:
    """The same code cannot be used twice, even inside the window."""
    _, secret = setup_totp(user)
    code = code_at(secret)
    confirm_totp(user, code)

    with pytest.raises(TotpError):
        verify_totp(user, code)


def test_old_code_is_refused(user: User) -> None:
    """A code outside the accepted window is refused."""
    _, secret = setup_totp(user)
    confirm_totp(user, code_at(secret))

    with pytest.raises(TotpError):
        verify_totp(user, code_at(secret, -5))


def test_verify_requires_a_confirmed_device(user: User) -> None:
    """An unconfirmed device cannot verify anything."""
    setup_totp(user)

    with pytest.raises(TotpError):
        verify_totp(user, "123456")


def test_corrupted_secret_is_refused(user: User) -> None:
    """A ciphertext that cannot be opened fails generically."""
    device, secret = setup_totp(user)
    confirm_totp(user, code_at(secret))
    TOTPDevice.objects.filter(pk=device.pk).update(secret="v1:AAAA")

    with pytest.raises(TotpError):
        verify_totp(user, code_at(secret, 1))


def test_device_is_unique_per_user(user: User) -> None:
    """A user holds exactly one device."""
    setup_totp(user)
    setup_totp(user)

    assert TOTPDevice.objects.filter(user=user).count() == 1
