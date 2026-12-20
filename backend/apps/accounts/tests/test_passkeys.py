"""Tests for passkey registration and login."""

from __future__ import annotations

import base64
import types

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from apps.accounts import passkeys
from apps.accounts.models import DeviceSession, User, WebAuthnCredential
from apps.accounts.services import PATIENT_SESSION_TIMEOUT
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db

PASSWORD = "fictitious-password-for-tests"
CREDENTIAL_ID = b"fictitious-credential-id"
PUBLIC_KEY = b"fictitious-public-key"


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh throttle counter."""
    cache.clear()


@pytest.fixture
def user() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-passkey-user",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def auth_client(client, user: User):
    """Return a client logged in as the patient."""
    client.force_login(user)
    return client


def encode(value: bytes) -> str:
    """Encode bytes the way the browser does."""
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def fake_registration(
    credential_id: bytes = CREDENTIAL_ID,
    sign_count: int = 0,
) -> types.SimpleNamespace:
    """Mimic ``VerifiedRegistration`` without an authenticator."""
    return types.SimpleNamespace(
        credential_id=credential_id,
        credential_public_key=PUBLIC_KEY,
        sign_count=sign_count,
        aaguid="00000000-0000-0000-0000-000000000000",
    )


def fake_authentication(new_sign_count: int = 1) -> types.SimpleNamespace:
    """Mimic ``VerifiedAuthentication``."""
    return types.SimpleNamespace(new_sign_count=new_sign_count)


def create_credential(
    user: User,
    credential_id: bytes = CREDENTIAL_ID,
    sign_count: int = 0,
) -> WebAuthnCredential:
    """Insert a credential directly for tests not covering registration."""
    return WebAuthnCredential.objects.create(
        user=user,
        credential_id=encode(credential_id),
        public_key=PUBLIC_KEY,
        sign_count=sign_count,
    )


def register(auth_client, credential: dict | None = None):
    """Run a full registration ceremony."""
    auth_client.post(reverse("passkey-register-options"))
    payload = credential or {"id": encode(CREDENTIAL_ID), "transports": ["internal"]}
    return auth_client.post(
        reverse("passkey-register"),
        {"credential": payload, "label": "phone"},
        content_type="application/json",
    )


def test_options_store_a_register_challenge(auth_client, settings) -> None:
    """Creation options are bound to one session challenge."""
    response = auth_client.post(reverse("passkey-register-options"))

    assert response.status_code == 200
    body = response.json()
    assert body["challenge"]
    assert body["rp"]["id"] == settings.WEBAUTHN_RP_ID
    assert body["authenticatorSelection"]["userVerification"] == "required"

    stored = auth_client.session[passkeys.CHALLENGE_SESSION_KEY]
    assert stored["kind"] == passkeys.CHALLENGE_KIND_REGISTER


def test_registration_stores_the_public_key(auth_client, user: User, monkeypatch) -> None:
    """A valid attestation stores metadata only and burns the challenge."""
    monkeypatch.setattr(
        passkeys,
        "verify_registration_response",
        lambda **kwargs: fake_registration(),
    )

    response = register(auth_client)

    assert response.status_code == 201
    record = WebAuthnCredential.objects.get(user=user)
    assert record.credential_id == encode(CREDENTIAL_ID)
    assert bytes(record.public_key) == PUBLIC_KEY
    assert record.label == "phone"
    assert record.transports == "internal"
    assert passkeys.CHALLENGE_SESSION_KEY not in auth_client.session
    assert AuditLog.objects.filter(action="webauthn.registered").exists()


def test_registration_without_options_is_refused(auth_client, monkeypatch) -> None:
    """No pending challenge means no registration."""
    called = {"count": 0}

    def spy(**kwargs):
        called["count"] += 1
        return fake_registration()

    monkeypatch.setattr(passkeys, "verify_registration_response", spy)

    response = auth_client.post(
        reverse("passkey-register"),
        {"credential": {"id": encode(CREDENTIAL_ID)}},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert called["count"] == 0
    assert not WebAuthnCredential.objects.exists()


def test_expired_challenge_is_refused(auth_client, monkeypatch) -> None:
    """A challenge older than five minutes cannot be replayed."""
    monkeypatch.setattr(passkeys, "CHALLENGE_TTL_SECONDS", -1)
    monkeypatch.setattr(
        passkeys,
        "verify_registration_response",
        lambda **kwargs: fake_registration(),
    )

    response = register(auth_client)

    assert response.status_code == 400
    assert not WebAuthnCredential.objects.exists()


def test_duplicate_credential_is_refused(auth_client, user: User, monkeypatch) -> None:
    """The same authenticator cannot be registered twice."""
    monkeypatch.setattr(
        passkeys,
        "verify_registration_response",
        lambda **kwargs: fake_registration(),
    )
    assert register(auth_client).status_code == 201

    response = register(auth_client)

    assert response.status_code == 400
    assert WebAuthnCredential.objects.filter(user=user).count() == 1


def test_verification_failure_is_refused(auth_client, monkeypatch) -> None:
    """A refused attestation stores nothing and burns the challenge."""

    def refuse(**kwargs):
        raise ValueError("invalid attestation")

    monkeypatch.setattr(passkeys, "verify_registration_response", refuse)

    response = register(auth_client)

    assert response.status_code == 400
    assert not WebAuthnCredential.objects.exists()
    assert passkeys.CHALLENGE_SESSION_KEY not in auth_client.session


def test_list_returns_only_own_credentials(auth_client, user: User) -> None:
    """Another account's passkeys are invisible."""
    create_credential(user)
    other = User.objects.create_user(
        username="fictitious-passkey-other",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    create_credential(other, credential_id=b"other-credential")

    response = auth_client.get(reverse("passkeys"))

    assert response.status_code == 200
    credentials = response.json()["credentials"]
    assert [item["credential_id"] for item in credentials] == [encode(CREDENTIAL_ID)]
    assert "public_key" not in credentials[0]


def test_delete_own_credential(auth_client, user: User) -> None:
    """The owner can revoke a passkey and the removal is audited."""
    create_credential(user)

    response = auth_client.delete(reverse("passkey-detail", args=[encode(CREDENTIAL_ID)]))

    assert response.status_code == 204
    assert not WebAuthnCredential.objects.filter(user=user).exists()
    assert AuditLog.objects.filter(action="webauthn.removed").exists()


def test_delete_other_credential_is_a_404(auth_client) -> None:
    """A key belonging to someone else is not even acknowledged."""
    other = User.objects.create_user(
        username="fictitious-passkey-victim",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    create_credential(other)

    response = auth_client.delete(reverse("passkey-detail", args=[encode(CREDENTIAL_ID)]))

    assert response.status_code == 404
    assert WebAuthnCredential.objects.filter(user=other).exists()


def test_login_options_are_public(client, user: User) -> None:
    """A usernameless login offers discoverable credentials."""
    create_credential(user)

    response = client.post(reverse("passkey-login-options"))

    assert response.status_code == 200
    body = response.json()
    assert body["challenge"]
    assert not body.get("allowCredentials")
    assert passkeys.CHALLENGE_SESSION_KEY in client.session


def test_login_options_narrow_to_a_username(client, user: User) -> None:
    """A given username restricts the allowed credentials."""
    create_credential(user)

    response = client.post(
        reverse("passkey-login-options"),
        {"username": user.get_username()},
        content_type="application/json",
    )

    assert response.status_code == 200
    allowed = response.json()["allowCredentials"]
    assert [item["id"] for item in allowed] == [encode(CREDENTIAL_ID)]


def test_unknown_username_leaks_no_existence(client) -> None:
    """An unknown account gets the same usernameless options."""
    response = client.post(
        reverse("passkey-login-options"),
        {"username": "fictitious-unknown-passkey-user"},
        content_type="application/json",
    )

    assert response.status_code == 200
    assert not response.json().get("allowCredentials")


def test_passkey_login_opens_a_session(client, user: User, monkeypatch) -> None:
    """A valid assertion updates the counter and opens the session."""
    record = create_credential(user, sign_count=5)
    monkeypatch.setattr(
        passkeys,
        "verify_authentication_response",
        lambda **kwargs: fake_authentication(new_sign_count=6),
    )
    client.post(reverse("passkey-login-options"))

    response = client.post(
        reverse("passkey-login"),
        {"credential": {"id": encode(CREDENTIAL_ID), "rawId": encode(CREDENTIAL_ID)}},
        content_type="application/json",
    )

    assert response.status_code == 200
    assert response.json() == {"authenticated": True, "role": User.Role.PATIENT}
    assert client.session["_auth_user_id"] == str(user.pk)
    assert client.session.get_expiry_age() == PATIENT_SESSION_TIMEOUT

    record.refresh_from_db()
    assert record.sign_count == 6
    assert record.last_used_at is not None
    success = AuditLog.objects.filter(action="auth.login_succeeded").latest("id")
    assert success.metadata == {"method": "passkey"}


def test_unknown_credential_is_refused(client) -> None:
    """An assertion for an unknown key opens nothing."""
    client.post(reverse("passkey-login-options"))

    response = client.post(
        reverse("passkey-login"),
        {"credential": {"id": encode(b"unknown-credential")}},
        content_type="application/json",
    )

    assert response.status_code == 401
    assert "_auth_user_id" not in client.session


def test_counter_regression_is_refused(client, user: User, monkeypatch) -> None:
    """A cloned authenticator is detected and refused."""
    create_credential(user, sign_count=5)
    monkeypatch.setattr(
        passkeys,
        "verify_authentication_response",
        lambda **kwargs: fake_authentication(new_sign_count=5),
    )
    client.post(reverse("passkey-login-options"))

    response = client.post(
        reverse("passkey-login"),
        {"credential": {"id": encode(CREDENTIAL_ID)}},
        content_type="application/json",
    )

    assert response.status_code == 401
    assert AuditLog.objects.filter(action="webauthn.counter_regression").exists()
    assert "_auth_user_id" not in client.session


def test_authentication_failure_is_refused(client, user: User, monkeypatch) -> None:
    """A bad signature is refused generically and audited."""
    create_credential(user)

    def refuse(**kwargs):
        raise ValueError("bad signature")

    monkeypatch.setattr(passkeys, "verify_authentication_response", refuse)
    client.post(reverse("passkey-login-options"))

    response = client.post(
        reverse("passkey-login"),
        {"credential": {"id": encode(CREDENTIAL_ID)}},
        content_type="application/json",
    )

    assert response.status_code == 401
    failure = AuditLog.objects.filter(action="auth.login_failed").latest("id")
    assert failure.metadata == {"reason": "passkey"}
    assert "_auth_user_id" not in client.session


def test_login_requires_a_pending_challenge(client, user: User, monkeypatch) -> None:
    """An assertion without its options is refused before any lookup."""
    create_credential(user)
    monkeypatch.setattr(
        passkeys,
        "verify_authentication_response",
        lambda **kwargs: fake_authentication(),
    )

    response = client.post(
        reverse("passkey-login"),
        {"credential": {"id": encode(CREDENTIAL_ID)}},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert "_auth_user_id" not in client.session


def test_challenge_cannot_be_replayed(client, user: User, monkeypatch) -> None:
    """A challenge is consumed by the first assertion, valid or not."""
    create_credential(user, sign_count=5)
    monkeypatch.setattr(
        passkeys,
        "verify_authentication_response",
        lambda **kwargs: fake_authentication(new_sign_count=6),
    )
    client.post(reverse("passkey-login-options"))
    payload = {"credential": {"id": encode(CREDENTIAL_ID)}}
    first = client.post(reverse("passkey-login"), payload, content_type="application/json")
    client.post(reverse("logout"))

    second = client.post(reverse("passkey-login"), payload, content_type="application/json")

    assert first.status_code == 200
    assert second.status_code == 400
    assert "_auth_user_id" not in client.session


def test_passkey_login_is_throttled(client) -> None:
    """Repeated assertions are rate limited."""
    statuses = [
        client.post(
            reverse("passkey-login"),
            {"credential": {"id": encode(b"unknown")}},
            content_type="application/json",
        ).status_code
        for _ in range(11)
    ]

    assert statuses[10] == 429


def test_passkey_login_options_are_throttled(client) -> None:
    """Login options cannot be used to open unlimited challenges."""
    statuses = [client.post(reverse("passkey-login-options")).status_code for _ in range(21)]

    assert statuses[:20] == [200] * 20
    assert statuses[20] == 429


def test_inactive_user_cannot_login_with_a_passkey(client, user: User, monkeypatch) -> None:
    """Deactivation wins over a previously registered passkey."""
    create_credential(user)
    user.is_active = False
    user.save(update_fields=["is_active"])
    monkeypatch.setattr(
        passkeys,
        "verify_authentication_response",
        lambda **kwargs: fake_authentication(new_sign_count=1),
    )
    client.post(reverse("passkey-login-options"))

    response = client.post(
        reverse("passkey-login"),
        {"credential": {"id": encode(CREDENTIAL_ID)}},
        content_type="application/json",
    )

    assert response.status_code == 401
    assert "_auth_user_id" not in client.session
    assert not DeviceSession.objects.filter(user=user).exists()
    failure = AuditLog.objects.filter(action="auth.login_failed").latest("id")
    assert failure.metadata == {"reason": "inactive"}


def test_anonymous_cannot_manage_passkeys(client) -> None:
    """Every management endpoint refuses anonymous callers."""
    assert client.get(reverse("passkeys")).status_code in {401, 403}
    assert client.post(reverse("passkey-register-options")).status_code in {401, 403}
    assert client.post(
        reverse("passkey-register"),
        {"credential": {"id": encode(CREDENTIAL_ID)}},
        content_type="application/json",
    ).status_code in {401, 403}
    assert client.delete(reverse("passkey-detail", args=[encode(CREDENTIAL_ID)])).status_code in {
        401,
        403,
    }


def test_browser_login_requires_a_csrf_token(user: User) -> None:
    """The public ceremony endpoints refuse cross-site posts."""
    strict = Client(enforce_csrf_checks=True)

    refused = strict.post(reverse("passkey-login-options"))
    assert refused.status_code == 403

    token = strict.get(reverse("csrf")).json()["csrfToken"]
    accepted = strict.post(
        reverse("passkey-login-options"),
        HTTP_X_CSRFTOKEN=token,
    )
    assert accepted.status_code == 200


def test_audit_holds_no_key_material(auth_client, monkeypatch) -> None:
    """The public key and credential id never reach the audit log."""
    monkeypatch.setattr(
        passkeys,
        "verify_registration_response",
        lambda **kwargs: fake_registration(),
    )
    assert register(auth_client).status_code == 201

    entries = list(
        AuditLog.objects.values("actor_role", "action", "target_type", "target_id", "metadata")
    )
    logged = str(entries)
    assert encode(PUBLIC_KEY) not in logged
    assert encode(CREDENTIAL_ID) not in logged
