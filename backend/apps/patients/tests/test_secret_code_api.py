"""Tests for the file secret code endpoints."""

from __future__ import annotations

import pytest
from django.core.cache import cache
from django.urls import reverse

from apps.accounts.models import User
from apps.patients.models import PatientProfile
from apps.patients.services import (
    SECRET_CODE_MAX_ATTEMPTS,
    get_or_create_profile,
    set_secret_code,
)

pytestmark = pytest.mark.django_db

PASSWORDS = "fictitious-password-for-tests"
SECRET = "123456"
SET_URL = "patient-secret-code"
VERIFY_URL = "patient-secret-code-verify"


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh throttle counter."""
    cache.clear()


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-secret-api-patient",
        password=PASSWORDS,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def auth_client(client, patient: User):
    """Return a client logged in as the patient."""
    client.force_login(patient)
    return client


def test_anonymous_is_refused(client) -> None:
    """No endpoint is reachable without a session."""
    assert client.post(reverse(SET_URL), {"code": SECRET}).status_code in {401, 403}
    assert client.post(reverse(VERIFY_URL), {"code": SECRET}).status_code in {401, 403}


def test_another_role_is_refused(client) -> None:
    """A doctor, a hospital admin and a super admin hold no patient file."""
    for role in (
        User.Role.DOCTOR,
        User.Role.HOSPITAL_ADMIN,
        User.Role.SUPER_ADMIN,
    ):
        user = User.objects.create_user(
            username=f"fictitious-secret-api-{role.value}",
            password=PASSWORDS,
            role=role,
        )
        client.force_login(user)

        response = client.post(reverse(SET_URL), {"code": SECRET})
        assert response.status_code == 403
        assert not PatientProfile.objects.filter(user=user).exists()


def test_set_then_verify(auth_client, patient: User) -> None:
    """The patient defines then verifies the code."""
    response = auth_client.post(reverse(SET_URL), {"code": SECRET}, content_type="application/json")
    assert response.status_code == 200

    profile = get_or_create_profile(patient)
    assert profile.secret_code_hash

    response = auth_client.post(
        reverse(VERIFY_URL), {"code": SECRET}, content_type="application/json"
    )
    assert response.status_code == 200
    assert response.json() == {"valid": True}


def test_short_code_is_refused(auth_client, patient: User) -> None:
    """A code outside six to twelve digits is refused."""
    response = auth_client.post(
        reverse(SET_URL), {"code": "12345"}, content_type="application/json"
    )

    assert response.status_code == 400
    assert not get_or_create_profile(patient).secret_code_hash


def test_wrong_code_is_refused(auth_client, patient: User) -> None:
    """A wrong verification returns a generic 400."""
    set_secret_code(get_or_create_profile(patient), SECRET)

    response = auth_client.post(
        reverse(VERIFY_URL), {"code": "654321"}, content_type="application/json"
    )
    assert response.status_code == 400


def test_locked_code_returns_423(auth_client, patient: User) -> None:
    """After five failures the endpoint reports the temporary lock."""
    set_secret_code(get_or_create_profile(patient), SECRET)
    for _ in range(SECRET_CODE_MAX_ATTEMPTS):
        auth_client.post(reverse(VERIFY_URL), {"code": "654321"}, content_type="application/json")

    # Ignore the per-minute throttle to observe the lock itself.
    cache.clear()

    response = auth_client.post(
        reverse(VERIFY_URL), {"code": SECRET}, content_type="application/json"
    )
    assert response.status_code == 423


def test_verify_is_throttled(auth_client, patient: User) -> None:
    """Repeated verifications are rate limited."""
    set_secret_code(get_or_create_profile(patient), SECRET)

    statuses = [
        auth_client.post(
            reverse(VERIFY_URL), {"code": "654321"}, content_type="application/json"
        ).status_code
        for _ in range(6)
    ]

    assert statuses[-1] == 429


def test_change_requires_the_current_code(auth_client, patient: User) -> None:
    """Changing the code without the current one is refused."""
    set_secret_code(get_or_create_profile(patient), SECRET)

    response = auth_client.post(
        reverse(SET_URL),
        {"code": "654321", "current_code": "000000"},
        content_type="application/json",
    )
    assert response.status_code == 400


def test_change_with_the_current_code(auth_client, patient: User) -> None:
    """The current code allows replacing the code."""
    set_secret_code(get_or_create_profile(patient), SECRET)

    response = auth_client.post(
        reverse(SET_URL),
        {"code": "654321", "current_code": SECRET},
        content_type="application/json",
    )
    assert response.status_code == 200
