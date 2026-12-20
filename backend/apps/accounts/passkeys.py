"""Passkey (WebAuthn) registration and authentication.

Challenges live in the session for five minutes and are consumed exactly
once. Only public keys and signature counters are stored; the private key
never leaves the authenticator and no biometric template reaches the server.
"""

from __future__ import annotations

import base64
import json
import logging
import time
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import options_to_json
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from apps.accounts.models import User, WebAuthnCredential
from apps.accounts.services import LoginError, open_session
from apps.audit.services import record_event

logger = logging.getLogger(__name__)

CHALLENGE_SESSION_KEY = "webauthn_challenge"
CHALLENGE_TTL_SECONDS = 5 * 60
CHALLENGE_KIND_REGISTER = "register"
CHALLENGE_KIND_LOGIN = "login"


class PasskeyError(Exception):
    """Generic passkey failure, never revealing the reason."""


class PasskeyChallengeError(PasskeyError):
    """The ceremony challenge is missing, expired or already used."""


def _b64url_encode(value: bytes) -> str:
    """Encode bytes as an unpadded base64url string."""
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    """Decode an unpadded base64url string."""
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _store_challenge(request: Any, challenge: bytes, kind: str) -> None:
    """Persist a single-use challenge in the session."""
    request.session[CHALLENGE_SESSION_KEY] = {
        "value": _b64url_encode(challenge),
        "kind": kind,
        "expires_at": time.time() + CHALLENGE_TTL_SECONDS,
    }


def _pop_challenge(request: Any, kind: str) -> bytes:
    """Consume the pending challenge; any failure burns it too."""
    data = request.session.pop(CHALLENGE_SESSION_KEY, None)
    if not isinstance(data, dict) or data.get("kind") != kind:
        raise PasskeyChallengeError("No pending passkey challenge.")

    try:
        expires_at = float(data["expires_at"])
        encoded = str(data["value"])
    except (KeyError, TypeError, ValueError) as exc:
        raise PasskeyChallengeError("Invalid passkey challenge.") from exc

    if time.time() > expires_at:
        raise PasskeyChallengeError("The passkey challenge has expired.")

    try:
        return _b64url_decode(encoded)
    except (TypeError, ValueError) as exc:
        raise PasskeyChallengeError("Invalid passkey challenge.") from exc


def describe_credential(credential: WebAuthnCredential) -> dict[str, Any]:
    """Serialise a credential for its owner; no key material leaves."""
    return {
        "credential_id": credential.credential_id,
        "label": credential.label,
        "created_at": credential.created_at.isoformat(),
        "last_used_at": (credential.last_used_at.isoformat() if credential.last_used_at else None),
    }


def list_credentials(user: User) -> list[WebAuthnCredential]:
    """Return the user's registered passkeys."""
    return list(user.webauthn_credentials.order_by("id"))


def remove_credential(user: User, credential_id: str) -> None:
    """Delete one of the user's passkeys; another owner's key is invisible."""
    record = user.webauthn_credentials.filter(credential_id=credential_id).first()
    if record is None:
        raise PasskeyError("Unknown passkey.")

    with transaction.atomic():
        record_id = record.pk
        record.delete()
        record_event(
            user,
            "webauthn.removed",
            target_type="webauthn_credential",
            target_id=record_id,
        )


def begin_registration(request: Any, user: User) -> dict[str, Any]:
    """Return creation options and store their challenge."""
    existing = [
        PublicKeyCredentialDescriptor(id=_b64url_decode(credential.credential_id))
        for credential in user.webauthn_credentials.all()
    ]
    options = generate_registration_options(
        rp_id=settings.WEBAUTHN_RP_ID,
        rp_name=settings.WEBAUTHN_RP_NAME,
        user_id=str(user.pk).encode("ascii"),
        user_name=user.get_username(),
        user_display_name=user.get_username(),
        exclude_credentials=existing,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
    )
    _store_challenge(request, options.challenge, CHALLENGE_KIND_REGISTER)
    return json.loads(options_to_json(options))


def _store_transports(credential: dict[str, Any]) -> str:
    """Keep the authenticator transports hint, bounded."""
    transports = credential.get("transports")
    if not isinstance(transports, list):
        response = credential.get("response")
        transports = response.get("transports") if isinstance(response, dict) else None
    if not isinstance(transports, list):
        return ""
    values = [item for item in transports if isinstance(item, str)]
    return ",".join(values)[:255]


def finish_registration(
    request: Any,
    user: User,
    credential: dict[str, Any],
    label: str = "",
) -> WebAuthnCredential:
    """Verify the attestation and store the public key once."""
    challenge = _pop_challenge(request, CHALLENGE_KIND_REGISTER)

    try:
        verified = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=settings.WEBAUTHN_RP_ID,
            expected_origin=settings.WEBAUTHN_ORIGIN,
            require_user_verification=True,
        )
    except Exception as exc:  # noqa: BLE001 - surface nothing to the client
        raise PasskeyError("Registration failed.") from exc

    credential_id = _b64url_encode(verified.credential_id)

    try:
        with transaction.atomic():
            record = WebAuthnCredential.objects.create(
                user=user,
                credential_id=credential_id,
                public_key=verified.credential_public_key,
                sign_count=verified.sign_count,
                transports=_store_transports(credential),
                aaguid=str(verified.aaguid or "")[:64],
                label=(label or "").strip()[:64],
            )
            record_event(
                user,
                "webauthn.registered",
                target_type="webauthn_credential",
                target_id=record.pk,
            )
    except IntegrityError as exc:
        raise PasskeyError("This passkey is already registered.") from exc

    return record


def begin_authentication(request: Any, username: str = "") -> dict[str, Any]:
    """Return request options; a username only narrows the allowed keys."""
    allow: list[PublicKeyCredentialDescriptor] = []
    if username:
        user = User.objects.filter(username=username).first()
        if user is not None:
            allow = [
                PublicKeyCredentialDescriptor(id=_b64url_decode(credential.credential_id))
                for credential in user.webauthn_credentials.all()
            ]

    options = generate_authentication_options(
        rp_id=settings.WEBAUTHN_RP_ID,
        allow_credentials=allow or None,
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    _store_challenge(request, options.challenge, CHALLENGE_KIND_LOGIN)
    return json.loads(options_to_json(options))


def _lookup_credential(credential: dict[str, Any]) -> WebAuthnCredential | None:
    """Find the stored credential by its normalised identifier."""
    if not isinstance(credential, dict):
        return None
    raw_id = credential.get("id")
    if not isinstance(raw_id, str) or not raw_id:
        return None
    try:
        credential_id = _b64url_encode(_b64url_decode(raw_id))
    except (TypeError, ValueError):
        return None
    return (
        WebAuthnCredential.objects.select_related("user")
        .filter(credential_id=credential_id)
        .first()
    )


def finish_authentication(request: Any, credential: dict[str, Any]) -> User:
    """Verify an assertion and open a session for its owner."""
    challenge = _pop_challenge(request, CHALLENGE_KIND_LOGIN)
    record = _lookup_credential(credential)
    if record is None:
        logger.warning("auth.passkey_failed: unknown credential")
        raise LoginError("Authentication failed.")

    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=settings.WEBAUTHN_RP_ID,
            expected_origin=settings.WEBAUTHN_ORIGIN,
            credential_public_key=bytes(record.public_key),
            credential_current_sign_count=record.sign_count,
            require_user_verification=True,
        )
    except Exception as exc:  # noqa: BLE001 - surface nothing to the client
        record_event(
            record.user,
            "auth.login_failed",
            target_type="auth",
            metadata={"reason": "passkey"},
        )
        raise LoginError("Authentication failed.") from exc

    if verified.new_sign_count and verified.new_sign_count <= record.sign_count:
        # A counter that goes backwards suggests a cloned authenticator.
        record_event(
            record.user,
            "webauthn.counter_regression",
            target_type="webauthn_credential",
            target_id=record.pk,
        )
        record_event(
            record.user,
            "auth.login_failed",
            target_type="auth",
            metadata={"reason": "passkey"},
        )
        raise LoginError("Authentication failed.")

    if not record.user.is_active:
        # Deactivation must win over every credential, including a valid passkey.
        record_event(
            record.user,
            "auth.login_failed",
            target_type="auth",
            metadata={"reason": "inactive"},
        )
        raise LoginError("Authentication failed.")

    with transaction.atomic():
        record.sign_count = verified.new_sign_count
        record.last_used_at = timezone.now()
        record.save(update_fields=["sign_count", "last_used_at"])
        record_event(
            record.user,
            "auth.login_succeeded",
            target_type="auth",
            metadata={"method": "passkey"},
        )

    open_session(request, record.user)
    return record.user
