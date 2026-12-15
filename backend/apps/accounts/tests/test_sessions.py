"""Tests for device sessions and remote logout (AUTH-06)."""

from __future__ import annotations

import base64
import types
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts import passkeys
from apps.accounts.middleware import SEEN_SESSION_KEY
from apps.accounts.models import DeviceSession, User, WebAuthnCredential
from apps.accounts.services import hash_session_key
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db

PASSWORD = "fictitious-password-for-tests"
ME_URL = "me"
SESSIONS_URL = "sessions"


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh throttle counter."""
    cache.clear()


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-device-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def other_patient() -> User:
    """Return another persisted patient."""
    return User.objects.create_user(
        username="fictitious-device-other",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


def encode(value: bytes) -> str:
    """Encode bytes as the browser does."""
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def login(client, user: User):
    """Log the user in with the password."""
    return client.post(
        reverse("login"),
        {"username": user.get_username(), "password": PASSWORD},
        content_type="application/json",
    )


def row_for(client) -> DeviceSession:
    """Return the tracked row of the client's current session."""
    return DeviceSession.objects.get(session_key_hash=hash_session_key(client.session.session_key))


def test_password_login_tracks_the_device(client, patient: User) -> None:
    """A password login records the device without the session key."""
    assert login(client, patient).status_code == 200

    row = row_for(client)
    assert row.user == patient
    assert row.revoked_at is None
    assert row.session_key_hash != client.session.session_key
    assert len(row.session_key_hash) == 64
    assert row.expires_at > timezone.now()


def test_passkey_login_tracks_the_device(client, patient: User, monkeypatch) -> None:
    """A passkey login records its device too."""
    WebAuthnCredential.objects.create(
        user=patient,
        credential_id=encode(b"fictitious-device-credential"),
        public_key=b"fictitious-public-key",
        sign_count=5,
    )
    monkeypatch.setattr(
        passkeys,
        "verify_authentication_response",
        lambda **kwargs: types.SimpleNamespace(new_sign_count=6),
    )
    client.post(reverse("passkey-login-options"))

    response = client.post(
        reverse("passkey-login"),
        {"credential": {"id": encode(b"fictitious-device-credential")}},
        content_type="application/json",
    )

    assert response.status_code == 200
    assert DeviceSession.objects.filter(user=patient, revoked_at__isnull=True).exists()


def test_list_marks_the_current_session_without_the_hash(client, patient: User) -> None:
    """The device list flags the caller and never returns the hash."""
    login(client, patient)

    response = client.get(reverse(SESSIONS_URL))

    assert response.status_code == 200
    sessions = response.json()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["current"] is True
    assert "session_key_hash" not in sessions[0]
    assert "session_key" not in sessions[0]


def test_list_shows_only_own_active_sessions(client, patient: User, other_patient: User) -> None:
    """Expired and foreign sessions are hidden."""
    login(client, patient)
    DeviceSession.objects.create(
        user=patient,
        session_key_hash=hash_session_key("expired-fictitious-session"),
        expires_at=timezone.now() - timedelta(minutes=1),
    )
    DeviceSession.objects.create(
        user=other_patient,
        session_key_hash=hash_session_key("foreign-fictitious-session"),
        expires_at=timezone.now() + timedelta(minutes=10),
    )

    sessions = client.get(reverse(SESSIONS_URL)).json()["sessions"]

    assert len(sessions) == 1
    assert sessions[0]["current"] is True


def test_revocation_disconnects_the_other_device(patient: User) -> None:
    """Revoking a device logs it out on its next request."""
    first = Client()
    second = Client()
    login(first, patient)
    login(second, patient)
    target = row_for(second)

    response = first.delete(reverse("session-detail", args=[target.pk]))

    assert response.status_code == 204
    target.refresh_from_db()
    assert target.revoked_at is not None
    assert second.get(reverse(ME_URL)).status_code in {401, 403}
    assert "_auth_user_id" not in second.session
    assert first.get(reverse(ME_URL)).status_code == 200


def test_revoking_another_users_session_is_a_404(
    client, patient: User, other_patient: User
) -> None:
    """A session id belonging to someone else is not acknowledged."""
    login(client, patient)
    foreign = DeviceSession.objects.create(
        user=other_patient,
        session_key_hash=hash_session_key("foreign-session"),
        expires_at=timezone.now() + timedelta(minutes=10),
    )

    response = client.delete(reverse("session-detail", args=[foreign.pk]))

    assert response.status_code == 404
    foreign.refresh_from_db()
    assert foreign.revoked_at is None


def test_revoking_the_current_session_logs_out(client, patient: User) -> None:
    """The caller can close its own session from the device list."""
    login(client, patient)
    current = row_for(client)

    response = client.delete(reverse("session-detail", args=[current.pk]))

    assert response.status_code == 204
    assert client.get(reverse(ME_URL)).status_code in {401, 403}


def test_logout_revokes_the_current_device(client, patient: User) -> None:
    """An explicit logout also closes the tracked device row."""
    login(client, patient)
    row = row_for(client)

    assert client.post(reverse("logout")).status_code == 204

    row.refresh_from_db()
    assert row.revoked_at is not None


def test_last_seen_is_refreshed_on_activity(client, patient: User) -> None:
    """The middleware updates the activity timestamp."""
    login(client, patient)
    row = row_for(client)
    old = timezone.now() - timedelta(hours=1)
    DeviceSession.objects.filter(pk=row.pk).update(last_seen_at=old)
    client.session.pop(SEEN_SESSION_KEY, None)
    client.session.save()

    assert client.get(reverse(ME_URL)).status_code == 200

    row.refresh_from_db()
    assert row.last_seen_at > old


def test_revoked_session_is_logged_out_by_the_middleware(client, patient: User) -> None:
    """A revoked row invalidates the session before the view runs."""
    login(client, patient)
    row = row_for(client)
    DeviceSession.objects.filter(pk=row.pk).update(revoked_at=timezone.now())

    response = client.get(reverse(ME_URL))

    assert response.status_code in {401, 403}
    assert "_auth_user_id" not in client.session


def test_untracked_session_still_works(client, patient: User) -> None:
    """A session opened before tracking stays valid until it expires."""
    client.force_login(patient)

    assert client.get(reverse(ME_URL)).status_code == 200
    assert not DeviceSession.objects.filter(user=patient).exists()


def test_anonymous_cannot_reach_device_sessions(client) -> None:
    """Nothing is reachable without a session."""
    assert client.get(reverse(SESSIONS_URL)).status_code in {401, 403}
    assert client.delete(reverse("session-detail", args=[1])).status_code in {401, 403}


def test_audit_holds_no_session_identifier(client, patient: User) -> None:
    """The audit log records the row id, never the key or its hash."""
    login(client, patient)
    row = row_for(client)
    session_key = client.session.session_key

    client.delete(reverse("session-detail", args=[row.pk]))

    entries = list(
        AuditLog.objects.values("actor_role", "action", "target_type", "target_id", "metadata")
    )
    logged = str(entries)
    assert session_key not in logged
    assert row.session_key_hash not in logged
