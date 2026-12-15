"""Tests for patient self-registration and email verification (AUTH-01)."""

from __future__ import annotations

import re
import time
from urllib.parse import parse_qs, urlparse

import pytest
from django.core import mail, signing
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.registration import (
    EMAIL_TOKEN_MAX_AGE,
    EMAIL_TOKEN_SALT,
    make_verification_token,
)
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db

EMAIL = "fictitious-signup@example.test"
PASSWORD = "Quartz-Lantern-42!"


@pytest.fixture(autouse=True)
def local_email(settings) -> None:
    """Send mail to memory and start with an empty outbox."""
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    mail.outbox.clear()


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh throttle counter."""
    cache.clear()


def register(client, email: str = EMAIL, password: str = PASSWORD):
    """Post a registration request."""
    return client.post(
        reverse("register"),
        {"email": email, "password": password},
        content_type="application/json",
    )


def verify(client, token: str):
    """Post a verification token."""
    return client.post(
        reverse("verify-email"),
        {"token": token},
        content_type="application/json",
    )


def token_from_email(message) -> str:
    """Extract the token from the link contained in the message body."""
    match = re.search(r"https?://\S+", message.body)
    assert match is not None
    return parse_qs(urlparse(match.group(0)).query)["token"][0]


def login(client, email: str = EMAIL, password: str = PASSWORD):
    """Post a password login."""
    return client.post(
        reverse("login"),
        {"username": email, "password": password},
        content_type="application/json",
    )


def test_registration_creates_an_inactive_patient(client) -> None:
    """A signup stores an inactive, Argon2-hashed patient and mails a link."""
    response = register(client)

    assert response.status_code == 202
    user = User.objects.get(username=EMAIL)
    assert user.email == EMAIL
    assert user.role == User.Role.PATIENT
    assert user.is_active is False
    assert user.email_verified_at is None
    assert user.check_password(PASSWORD)
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == [EMAIL]
    assert AuditLog.objects.filter(action="auth.registered", actor_id=user.pk).exists()


def test_duplicate_registration_is_indistinguishable(client) -> None:
    """A second signup does not create an account and answers the same."""
    assert register(client).status_code == 202
    mail.outbox.clear()

    response = register(client, email=EMAIL.upper())

    assert response.status_code == 202
    assert User.objects.filter(username__iexact=EMAIL).count() == 1
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == [EMAIL]


def test_short_password_is_refused(client) -> None:
    """Fewer than twelve characters is refused."""
    response = register(client, password="Short-123")

    assert response.status_code == 400
    assert "password" in response.json()
    assert not User.objects.exists()
    assert not mail.outbox


def test_numeric_password_is_refused(client) -> None:
    """An all-digit password is refused even at twelve characters."""
    response = register(client, password="123456789012")

    assert response.status_code == 400
    assert not User.objects.exists()


def test_password_similar_to_the_address_is_refused(client) -> None:
    """The similarity validator rejects the address as the password."""
    email = "fictitious-long-address@example.test"

    response = register(client, email=email, password=email)

    assert response.status_code == 400
    assert not User.objects.exists()


def test_verification_activates_the_account(client) -> None:
    """The emailed token activates the account and allows login."""
    register(client)
    token = token_from_email(mail.outbox[0])

    response = verify(client, token)

    assert response.status_code == 200
    assert response.json() == {"verified": True}
    user = User.objects.get(username=EMAIL)
    assert user.is_active is True
    assert user.email_verified_at is not None
    assert AuditLog.objects.filter(action="auth.email_verified", actor_id=user.pk).exists()
    assert login(client).status_code == 200


def test_invalid_token_is_refused(client) -> None:
    """A garbage token changes nothing."""
    assert verify(client, "not-a-token").status_code == 400


def test_expired_token_is_refused(client, monkeypatch) -> None:
    """A token older than 24 hours cannot activate anything."""
    register(client)
    user = User.objects.get(username=EMAIL)
    now = time.time()
    monkeypatch.setattr(signing.time, "time", lambda: now - 2 * EMAIL_TOKEN_MAX_AGE)
    expired = make_verification_token(user)
    monkeypatch.setattr(signing.time, "time", lambda: now)

    assert verify(client, expired).status_code == 400
    user.refresh_from_db()
    assert user.is_active is False


def test_token_is_bound_to_the_address(client) -> None:
    """A token carrying another address is refused."""
    register(client)
    user = User.objects.get(username=EMAIL)
    mismatched = signing.dumps(
        {"uid": user.pk, "email": "fictitious-other@example.test"},
        salt=EMAIL_TOKEN_SALT,
        compress=True,
    )

    assert verify(client, mismatched).status_code == 400
    user.refresh_from_db()
    assert user.is_active is False


def test_verification_is_idempotent(client) -> None:
    """Replaying a valid token is harmless and audited once."""
    register(client)
    token = token_from_email(mail.outbox[0])
    assert verify(client, token).status_code == 200

    assert verify(client, token).status_code == 200
    assert AuditLog.objects.filter(action="auth.email_verified").count() == 1


def test_resend_sends_a_new_link(client) -> None:
    """A pending account can request another link."""
    register(client)
    mail.outbox.clear()

    response = client.post(
        reverse("resend-verification"),
        {"email": EMAIL},
        content_type="application/json",
    )

    assert response.status_code == 202
    assert len(mail.outbox) == 1
    assert verify(client, token_from_email(mail.outbox[0])).status_code == 200


def test_resend_is_generic_for_unknown_or_verified_accounts(client) -> None:
    """Unknown and already-verified addresses get the same answer, no mail."""
    response = client.post(
        reverse("resend-verification"),
        {"email": "fictitious-unknown@example.test"},
        content_type="application/json",
    )
    assert response.status_code == 202
    assert not mail.outbox

    register(client)
    verify(client, token_from_email(mail.outbox[0]))
    mail.outbox.clear()

    response = client.post(
        reverse("resend-verification"),
        {"email": EMAIL},
        content_type="application/json",
    )
    assert response.status_code == 202
    assert not mail.outbox


def test_unverified_login_is_refused(client) -> None:
    """An inactive account cannot log in before verification."""
    register(client)

    assert login(client).status_code == 401


def test_registration_is_throttled(client) -> None:
    """Repeated signups are rate limited."""
    statuses = [
        register(client, email=f"fictitious-signup-{index}@example.test").status_code
        for index in range(6)
    ]

    assert statuses[-1] == 429


def test_audit_holds_no_secret(client) -> None:
    """The audit log never receives the password, address or token."""
    register(client)
    token = token_from_email(mail.outbox[0])
    verify(client, token)

    entries = list(
        AuditLog.objects.values("actor_role", "action", "target_type", "target_id", "metadata")
    )
    logged = str(entries)
    assert PASSWORD not in logged
    assert EMAIL not in logged
    assert token not in logged


def test_browser_registration_requires_a_csrf_token() -> None:
    """The public signup endpoint refuses cross-site posts."""
    strict = Client(enforce_csrf_checks=True)
    payload = {"email": EMAIL, "password": PASSWORD}

    refused = strict.post(reverse("register"), payload, content_type="application/json")
    assert refused.status_code == 403

    token = strict.get(reverse("csrf")).json()["csrfToken"]
    accepted = strict.post(
        reverse("register"),
        payload,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )
    assert accepted.status_code == 202


def test_verification_token_is_usable_by_the_service() -> None:
    """Guard: the helper and the emailed link carry the same token format."""
    user = User.objects.create_user(
        username=EMAIL,
        email=EMAIL,
        password=PASSWORD,
        role=User.Role.PATIENT,
        is_active=False,
    )

    token = make_verification_token(user)

    payload = signing.loads(token, salt=EMAIL_TOKEN_SALT)
    assert payload == {"uid": user.pk, "email": EMAIL}
