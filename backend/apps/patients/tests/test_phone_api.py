"""Tests for the patient phone verification endpoints."""

from __future__ import annotations

import re

import pytest
from django.core.cache import cache
from django.urls import reverse

from apps.accounts.models import User
from apps.patients import phone
from apps.patients.models import PatientProfile, PhoneVerificationChallenge
from apps.patients.services import get_or_create_profile

pytestmark = pytest.mark.django_db

PASSWORDS = "fictitious-password-for-tests"
STATUS_URL = "patient-phone"
REQUEST_URL = "patient-phone-request-code"
VERIFY_URL = "patient-phone-verify"
NOTIFICATIONS_URL = "patient-phone-notifications"
CODE_PATTERN = re.compile(r"\b(\d{6})\b")


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh throttle counter."""
    cache.clear()


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-phone-api-patient",
        password=PASSWORDS,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def auth_client(client, patient: User):
    """Return a client logged in as the patient."""
    client.force_login(patient)
    return client


def test_anonymous_is_refused(client) -> None:
    """Every phone endpoint refuses an unauthenticated caller."""
    assert client.get(reverse(STATUS_URL)).status_code in {401, 403}
    assert client.post(
        reverse(REQUEST_URL), {"phone": "0612345678"}, content_type="application/json"
    ).status_code in {401, 403}
    assert client.post(
        reverse(VERIFY_URL), {"code": "123456"}, content_type="application/json"
    ).status_code in {401, 403}
    assert client.post(
        reverse(NOTIFICATIONS_URL),
        {"enabled": True},
        content_type="application/json",
    ).status_code in {401, 403}


def test_other_roles_are_refused_without_side_effects(client) -> None:
    """Doctors and administrators never access patient phone endpoints."""
    for role in (
        User.Role.DOCTOR,
        User.Role.HOSPITAL_ADMIN,
        User.Role.SUPER_ADMIN,
    ):
        user = User.objects.create_user(
            username=f"fictitious-phone-api-{role.value}",
            password=PASSWORDS,
            role=role,
        )
        client.force_login(user)
        assert client.get(reverse(STATUS_URL)).status_code == 403
        assert (
            client.post(
                reverse(REQUEST_URL),
                {"phone": "0612345678"},
                content_type="application/json",
            ).status_code
            == 403
        )
        assert (
            client.post(
                reverse(VERIFY_URL),
                {"code": "123456"},
                content_type="application/json",
            ).status_code
            == 403
        )
        assert (
            client.post(
                reverse(NOTIFICATIONS_URL),
                {"enabled": True},
                content_type="application/json",
            ).status_code
            == 403
        )
        assert not PatientProfile.objects.filter(user=user).exists()


def test_full_verification_and_opt_in_flow(auth_client, patient, monkeypatch) -> None:
    """Request a code, verify it, then turn SMS notifications on and off."""
    calls: list[dict] = []

    def fake_send(to: str, body: str) -> None:
        calls.append({"to": to, "body": body})

    monkeypatch.setattr(phone, "send_sms", fake_send)

    response = auth_client.post(
        reverse(REQUEST_URL),
        {"phone": "06 12 34 56 78"},
        content_type="application/json",
    )
    assert response.status_code == 202
    assert response.json() == {"sent": True}
    assert "612345678" not in response.content.decode()
    assert calls[0]["to"] == "+212612345678"
    code = CODE_PATTERN.search(calls[0]["body"]).group(1)
    assert code not in response.content.decode()

    status_response = auth_client.get(reverse(STATUS_URL))
    assert status_response.status_code == 200
    assert status_response.json() == {
        "phone_configured": False,
        "phone_masked": "",
        "phone_verified": False,
        "sms_notifications_enabled": False,
    }

    verify_response = auth_client.post(
        reverse(VERIFY_URL), {"code": code}, content_type="application/json"
    )
    assert verify_response.status_code == 200
    assert verify_response.json() == {
        "verified": True,
        "phone_configured": True,
        "phone_masked": "+212•••••••78",
        "phone_verified": True,
        "sms_notifications_enabled": False,
    }
    assert "612345678" not in verify_response.content.decode()

    profile = get_or_create_profile(patient)
    profile.refresh_from_db()
    assert profile.phone_verified_at is not None
    assert "612345678" not in profile.encrypted_phone

    enable = auth_client.post(
        reverse(NOTIFICATIONS_URL),
        {"enabled": True},
        content_type="application/json",
    )
    assert enable.status_code == 200
    assert enable.json()["sms_notifications_enabled"] is True

    disable = auth_client.post(
        reverse(NOTIFICATIONS_URL),
        {"enabled": False},
        content_type="application/json",
    )
    assert disable.status_code == 200
    assert disable.json()["sms_notifications_enabled"] is False


def test_request_code_returns_503_when_sms_is_not_configured(auth_client, patient) -> None:
    """Without a provider the endpoint refuses instead of pretending to send."""
    response = auth_client.post(
        reverse(REQUEST_URL), {"phone": "0612345678"}, content_type="application/json"
    )

    assert response.status_code == 503
    assert "provider" not in response.json()["detail"].lower()
    assert not PhoneVerificationChallenge.objects.filter(consumed_at__isnull=True).exists()


def test_invalid_phone_is_refused_by_serializer(auth_client) -> None:
    """A malformed number is rejected before any challenge."""
    response = auth_client.post(
        reverse(REQUEST_URL), {"phone": "abc"}, content_type="application/json"
    )

    assert response.status_code == 400
    assert not PhoneVerificationChallenge.objects.exists()


def test_malformed_code_is_refused(auth_client) -> None:
    """A code that is not six digits never reaches verification."""
    response = auth_client.post(
        reverse(VERIFY_URL), {"code": "12ab"}, content_type="application/json"
    )
    assert response.status_code == 400


def test_enable_sms_before_verification_is_refused(auth_client, patient) -> None:
    """Turning SMS notifications on requires a verified number."""
    response = auth_client.post(
        reverse(NOTIFICATIONS_URL),
        {"enabled": True},
        content_type="application/json",
    )

    assert response.status_code == 400
    profile = get_or_create_profile(patient)
    profile.refresh_from_db()
    assert profile.sms_notifications_enabled is False


def test_verify_is_throttled(auth_client) -> None:
    """Repeated code submissions are rate limited."""
    statuses = [
        auth_client.post(
            reverse(VERIFY_URL), {"code": "123456"}, content_type="application/json"
        ).status_code
        for _ in range(6)
    ]

    assert statuses[-1] == 429


def test_request_code_is_throttled(auth_client, monkeypatch) -> None:
    """Repeated code requests are rate limited."""
    monkeypatch.setattr(phone, "send_sms", lambda to, body: None)

    statuses = [
        auth_client.post(
            reverse(REQUEST_URL),
            {"phone": "0612345678"},
            content_type="application/json",
        ).status_code
        for _ in range(6)
    ]

    assert statuses[-1] == 429
