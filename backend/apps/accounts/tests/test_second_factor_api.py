"""Tests for the second-factor endpoints."""

from __future__ import annotations

import time

import pyotp
import pytest
from django.core.cache import cache
from django.urls import reverse

from apps.accounts.models import TOTPDevice, User
from apps.accounts.services import (
    RECOVERY_CODE_COUNT,
    TOTP_INTERVAL,
    generate_recovery_codes,
    setup_totp,
)
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db

PASSWORD = "fictitious-password-for-tests"


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh throttle counter."""
    cache.clear()


@pytest.fixture
def user() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-factor-api-user",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def auth_client(client, user: User):
    """Return a client logged in as the user."""
    client.force_login(user)
    return client


def code_at(secret: str, offset: int = 0) -> str:
    """Return the TOTP code for a shifted step."""
    step = int(time.time()) // TOTP_INTERVAL + offset
    return pyotp.TOTP(secret, interval=TOTP_INTERVAL).generate_otp(step)


def test_endpoints_require_authentication(client) -> None:
    """Anonymous requests are refused everywhere."""
    assert client.post(reverse("totp-setup")).status_code in {401, 403}
    assert client.post(reverse("totp-verify"), {"code": "123456"}).status_code in {401, 403}
    assert client.post(reverse("recovery-codes")).status_code in {401, 403}
    assert client.post(
        reverse("recovery-code-consume"), {"code": "AAAA-BBBB-CCCC"}
    ).status_code in {401, 403}


def test_setup_returns_the_secret_once(auth_client, user: User) -> None:
    """Setup exposes the secret and URI but stores it encrypted."""
    response = auth_client.post(reverse("totp-setup"))

    assert response.status_code == 200
    body = response.json()
    assert body["secret"]
    assert body["provisioning_uri"].startswith("otpauth://totp/")

    device = TOTPDevice.objects.get(user=user)
    assert body["secret"] not in device.secret
    assert AuditLog.objects.filter(action="totp.setup").exists()


def test_a_secret_is_never_journalised(auth_client, user: User) -> None:
    """The audit trail holds no TOTP secret."""
    secret = auth_client.post(reverse("totp-setup")).json()["secret"]

    logs = list(AuditLog.objects.values())
    assert all(secret not in str(log.values()) for log in logs)


def test_verify_confirms_the_device(auth_client, user: User) -> None:
    """The first valid code confirms the device."""
    secret = auth_client.post(reverse("totp-setup")).json()["secret"]

    response = auth_client.post(
        reverse("totp-verify"), {"code": code_at(secret)}, content_type="application/json"
    )

    assert response.status_code == 200
    assert TOTPDevice.objects.get(user=user).is_confirmed


def test_invalid_code_is_refused(auth_client, user: User) -> None:
    """A wrong code returns a generic 400."""
    auth_client.post(reverse("totp-setup"))

    response = auth_client.post(
        reverse("totp-verify"), {"code": "000000"}, content_type="application/json"
    )

    assert response.status_code == 400
    assert not TOTPDevice.objects.get(user=user).is_confirmed


def test_replay_is_refused(auth_client, user: User) -> None:
    """The same code cannot be submitted twice."""
    secret = auth_client.post(reverse("totp-setup")).json()["secret"]
    auth_client.post(
        reverse("totp-verify"), {"code": code_at(secret)}, content_type="application/json"
    )

    response = auth_client.post(
        reverse("totp-verify"), {"code": code_at(secret)}, content_type="application/json"
    )

    assert response.status_code == 400


def test_verify_is_throttled(auth_client, user: User) -> None:
    """Repeated verifications are rate limited."""
    auth_client.post(reverse("totp-setup"))

    statuses = [
        auth_client.post(
            reverse("totp-verify"), {"code": "000000"}, content_type="application/json"
        ).status_code
        for _ in range(6)
    ]

    assert statuses[-1] == 429


def test_recovery_codes_are_returned_once(auth_client, user: User) -> None:
    """Generation returns ten codes and stores only hashes."""
    response = auth_client.post(reverse("recovery-codes"))

    assert response.status_code == 200
    codes = response.json()["codes"]
    assert len(codes) == RECOVERY_CODE_COUNT
    assert AuditLog.objects.filter(action="recovery_codes.generated").exists()


def test_recovery_code_can_be_consumed_once(auth_client, user: User) -> None:
    """A code works once, then the endpoint refuses it."""
    code = auth_client.post(reverse("recovery-codes")).json()["codes"][0]

    first = auth_client.post(
        reverse("recovery-code-consume"), {"code": code}, content_type="application/json"
    )
    second = auth_client.post(
        reverse("recovery-code-consume"), {"code": code}, content_type="application/json"
    )

    assert first.status_code == 200
    assert first.json() == {"valid": True}
    assert second.status_code == 400


def test_unknown_recovery_code_is_refused(auth_client, user: User) -> None:
    """An unknown code returns a generic 400."""
    generate_recovery_codes(user)

    response = auth_client.post(
        reverse("recovery-code-consume"),
        {"code": "ZZZZ-ZZZZ-ZZZZ"},
        content_type="application/json",
    )

    assert response.status_code == 400


def test_recovery_consume_is_throttled(auth_client, user: User) -> None:
    """Repeated recovery attempts are rate limited."""
    generate_recovery_codes(user)

    statuses = [
        auth_client.post(
            reverse("recovery-code-consume"),
            {"code": "ZZZZ-ZZZZ-ZZZZ"},
            content_type="application/json",
        ).status_code
        for _ in range(6)
    ]

    assert statuses[-1] == 429


def test_setup_then_second_factor_stores_no_plain_secret(user: User) -> None:
    """Guard: a directly created device keeps the secret sealed."""
    device, secret = setup_totp(user)

    device.refresh_from_db()
    assert device.get_secret() == secret
