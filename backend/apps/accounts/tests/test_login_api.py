"""Tests for the login, logout and account-state endpoints."""

from __future__ import annotations

import time

import pyotp
import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from apps.accounts.models import TOTPDevice, User
from apps.accounts.services import (
    OTHER_SESSION_TIMEOUT,
    PATIENT_SESSION_TIMEOUT,
    TOTP_INTERVAL,
    confirm_totp,
    setup_totp,
)
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db

PASSWORD = "fictitious-password-for-tests"
LOGIN_URL = "login"
LOGOUT_URL = "logout"
ME_URL = "me"


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh throttle counter."""
    cache.clear()


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-login-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


def code_at(secret: str, offset: int = 0) -> str:
    """Return the TOTP code for a shifted step."""
    step = int(time.time()) // TOTP_INTERVAL + offset
    return pyotp.TOTP(secret, interval=TOTP_INTERVAL).generate_otp(step)


def login(client, username: str, password: str = PASSWORD, **extra):
    """Post a login request as JSON."""
    payload = {"username": username, "password": password, **extra}
    return client.post(reverse(LOGIN_URL), payload, content_type="application/json")


def bad_code(secret: str) -> str:
    """Return a six-digit code that is not the current valid one."""
    valid = code_at(secret)
    return "111111" if valid == "000000" else "000000"


def test_login_succeeds_without_a_second_factor(client, patient: User) -> None:
    """A patient with no TOTP device logs in with the password only."""
    response = login(client, patient.get_username())

    assert response.status_code == 200
    assert response.json() == {"authenticated": True, "role": User.Role.PATIENT}
    assert client.session["_auth_user_id"] == str(patient.pk)
    assert client.session.get_expiry_age() == PATIENT_SESSION_TIMEOUT
    assert AuditLog.objects.filter(action="auth.login_succeeded").exists()


def test_doctor_session_is_shorter(client) -> None:
    """Non-patient roles get the ten-minute idle lifetime."""
    doctor = User.objects.create_user(
        username="fictitious-login-doctor",
        password=PASSWORD,
        role=User.Role.DOCTOR,
    )

    response = login(client, doctor.get_username())

    assert response.status_code == 200
    assert client.session.get_expiry_age() == OTHER_SESSION_TIMEOUT


def test_wrong_password_is_refused_generically(client, patient: User) -> None:
    """A bad password returns a generic 401 and is audited."""
    response = login(client, patient.get_username(), password="wrong-fictitious-password")

    assert response.status_code == 401
    assert set(response.json()) == {"detail"}
    assert "_auth_user_id" not in client.session
    assert AuditLog.objects.filter(action="auth.login_failed").exists()


def test_unknown_user_is_refused(client) -> None:
    """An unknown account is refused exactly like a wrong password."""
    response = login(client, "fictitious-unknown-account")

    assert response.status_code == 401
    assert set(response.json()) == {"detail"}
    assert not AuditLog.objects.filter(action="auth.login_failed").exists()


def test_inactive_user_is_refused(client) -> None:
    """A deactivated account cannot open a session."""
    inactive = User.objects.create_user(
        username="fictitious-inactive-user",
        password=PASSWORD,
        role=User.Role.PATIENT,
        is_active=False,
    )

    response = login(client, inactive.get_username())

    assert response.status_code == 401
    assert "_auth_user_id" not in client.session


def test_second_factor_is_required_when_registered(client, patient: User) -> None:
    """The password alone does not open a session once TOTP is confirmed."""
    setup_totp(patient)
    secret = TOTPDevice.objects.get(user=patient).get_secret()
    confirm_totp(patient, code_at(secret))

    response = login(client, patient.get_username())

    assert response.status_code == 401
    assert response.json()["second_factor_required"] is True
    assert "_auth_user_id" not in client.session


def test_login_with_totp_succeeds(client, patient: User) -> None:
    """Password plus a fresh TOTP code opens the session."""
    _, secret = setup_totp(patient)
    confirm_totp(patient, code_at(secret))

    response = login(client, patient.get_username(), totp_code=code_at(secret, 1))

    assert response.status_code == 200
    assert client.session["_auth_user_id"] == str(patient.pk)


def test_wrong_totp_is_refused(client, patient: User) -> None:
    """A bad second factor returns a generic 401 and is audited."""
    _, secret = setup_totp(patient)
    confirm_totp(patient, code_at(secret))

    response = login(client, patient.get_username(), totp_code=bad_code(secret))

    assert response.status_code == 401
    assert "_auth_user_id" not in client.session
    failure = AuditLog.objects.filter(action="auth.login_failed").latest("id")
    assert failure.metadata == {"reason": "second_factor"}


def test_replayed_totp_is_refused(client, patient: User) -> None:
    """A code already used for one login cannot open a second session."""
    _, secret = setup_totp(patient)
    confirm_totp(patient, code_at(secret))
    code = code_at(secret, 1)
    assert login(client, patient.get_username(), totp_code=code).status_code == 200
    client.post(reverse(LOGOUT_URL))

    response = login(client, patient.get_username(), totp_code=code)

    assert response.status_code == 401
    assert "_auth_user_id" not in client.session


def test_unconfirmed_device_does_not_require_totp(client, patient: User) -> None:
    """A pending registration is not a second factor yet."""
    setup_totp(patient)

    response = login(client, patient.get_username())

    assert response.status_code == 200


def test_login_is_throttled(client, patient: User) -> None:
    """Repeated login attempts are rate limited."""
    statuses = [
        login(client, patient.get_username(), password="wrong-fictitious-password").status_code
        for _ in range(6)
    ]

    assert statuses[-1] == 429


def test_session_key_rotates_on_login(client, patient: User) -> None:
    """A pre-login session identifier never becomes the authenticated one."""
    client.session["probe"] = "anonymous"
    client.session.save()
    anonymous_key = client.session.session_key

    assert login(client, patient.get_username()).status_code == 200

    assert client.session.session_key != anonymous_key


def test_browser_login_requires_a_csrf_token(patient: User) -> None:
    """A cross-site login attempt is refused; the token endpoint unblocks it."""
    strict = Client(enforce_csrf_checks=True)
    payload = {"username": patient.get_username(), "password": PASSWORD}

    refused = strict.post(reverse(LOGIN_URL), payload, content_type="application/json")
    assert refused.status_code == 403
    assert "_auth_user_id" not in strict.session

    token = strict.get(reverse("csrf")).json()["csrfToken"]
    accepted = strict.post(
        reverse(LOGIN_URL),
        payload,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )
    assert accepted.status_code == 200


def test_logout_clears_the_session(client, patient: User) -> None:
    """Logout destroys the session and the account endpoint refuses access."""
    login(client, patient.get_username())

    response = client.post(reverse(LOGOUT_URL))

    assert response.status_code == 204
    assert client.get(reverse(ME_URL)).status_code in {401, 403}


def test_me_requires_authentication(client) -> None:
    """The account endpoint is never public."""
    assert client.get(reverse(ME_URL)).status_code in {401, 403}


def test_me_returns_account_state(client, patient: User) -> None:
    """The endpoint describes the account and its second factor only."""
    login(client, patient.get_username())

    body = client.get(reverse(ME_URL)).json()

    assert body == {
        "username": patient.get_username(),
        "role": User.Role.PATIENT,
        "totp_confirmed": False,
        "language": User.Language.FRENCH,
    }

    _, secret = setup_totp(patient)
    confirm_totp(patient, code_at(secret))

    assert client.get(reverse(ME_URL)).json()["totp_confirmed"] is True


def test_audit_holds_no_secret(client, patient: User) -> None:
    """Neither the password nor the TOTP code reaches the audit log."""
    _, secret = setup_totp(patient)
    confirm_totp(patient, code_at(secret))
    wrong_code = bad_code(secret)

    login(client, patient.get_username(), totp_code=wrong_code)

    entries = list(
        AuditLog.objects.values(
            "actor_role",
            "action",
            "target_type",
            "target_id",
            "metadata",
        )
    )
    logged = str(entries)
    assert PASSWORD not in logged
    assert wrong_code not in logged
    assert secret not in logged
