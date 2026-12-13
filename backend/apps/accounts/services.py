"""Second factors: TOTP devices and one-time recovery codes.

The TOTP secret is encrypted with the master key; recovery codes are Argon2
hashed. Neither is ever journalised or returned after setup.
"""

from __future__ import annotations

import secrets
import string
import time

import pyotp
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import RecoveryCode, TOTPDevice
from apps.audit.services import record_event
from apps.patients.crypto import EncryptionError

TOTP_INTERVAL = 30
TOTP_VALID_WINDOW = 1
TOTP_ISSUER = "APE-scours"

RECOVERY_CODE_COUNT = 10
RECOVERY_CODE_ALPHABET = string.ascii_uppercase + string.digits
RECOVERY_CODE_LENGTH = 12


class TotpError(Exception):
    """Generic second-factor failure, never revealing why."""


class RecoveryCodeError(Exception):
    """Generic recovery failure: never reveals whether a code exists."""


def _normalize(value: str) -> str:
    """Normalise a submitted code."""
    return (value or "").strip().upper().replace(" ", "")


def setup_totp(user) -> tuple[TOTPDevice, str]:
    """Create or reset the user's TOTP device and return its secret once."""
    secret = pyotp.random_base32()

    with transaction.atomic():
        device, _ = TOTPDevice.objects.get_or_create(user=user)
        device.set_secret(secret)
        device.confirmed_at = None
        device.last_used_step = None
        device.save(
            update_fields=[
                "secret",
                "confirmed_at",
                "last_used_step",
                "updated_at",
            ]
        )
        record_event(
            user,
            "totp.setup",
            target_type="totp_device",
            target_id=device.pk,
        )

    return device, secret


def totp_provisioning_uri(user, secret: str) -> str:
    """Return the otpauth URI to display as a QR code client-side."""
    return pyotp.TOTP(secret, interval=TOTP_INTERVAL).provisioning_uri(
        name=user.get_username(),
        issuer_name=TOTP_ISSUER,
    )


def _totp(device: TOTPDevice) -> pyotp.TOTP:
    """Build the TOTP helper from the encrypted secret."""
    try:
        secret = device.get_secret()
    except (EncryptionError, UnicodeDecodeError) as exc:
        raise TotpError("The second factor is unavailable.") from exc
    return pyotp.TOTP(secret, interval=TOTP_INTERVAL)


def _consume_code(device: TOTPDevice, code: str) -> bool:
    """Accept one unused code from the allowed window."""
    raw = (code or "").strip().replace(" ", "")
    if not raw.isdigit():
        return False

    totp = _totp(device)
    current_step = int(time.time()) // TOTP_INTERVAL

    for offset in range(-TOTP_VALID_WINDOW, TOTP_VALID_WINDOW + 1):
        step = current_step + offset
        if secrets.compare_digest(totp.generate_otp(step), raw):
            if device.last_used_step is not None and step <= device.last_used_step:
                return False
            device.last_used_step = step
            device.save(update_fields=["last_used_step", "updated_at"])
            return True

    return False


def confirm_totp(user, code: str) -> TOTPDevice:
    """Confirm a pending device with its first valid code."""
    device = TOTPDevice.objects.filter(user=user).first()
    if device is None or device.is_confirmed:
        raise TotpError("No pending second factor.")

    if not _consume_code(device, code):
        raise TotpError("Invalid code.")

    device.confirmed_at = timezone.now()
    device.save(update_fields=["confirmed_at", "updated_at"])
    record_event(
        user,
        "totp.confirmed",
        target_type="totp_device",
        target_id=device.pk,
    )
    return device


def verify_totp(user, code: str) -> bool:
    """Check a code from a confirmed device, refusing replays."""
    device = TOTPDevice.objects.filter(user=user).first()
    if device is None or not device.is_confirmed:
        raise TotpError("No confirmed second factor.")

    if not _consume_code(device, code):
        raise TotpError("Invalid code.")

    record_event(
        user,
        "totp.verified",
        target_type="totp_device",
        target_id=device.pk,
    )
    return True


def _fresh_recovery_code() -> str:
    """Return a formatted, high-entropy recovery code."""
    raw = "".join(secrets.choice(RECOVERY_CODE_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def generate_recovery_codes(user) -> list[str]:
    """Replace all recovery codes and return the new ones, once.

    Previous codes are discarded: a lost sheet cannot be replayed.
    """
    with transaction.atomic():
        RecoveryCode.objects.filter(user=user).delete()

        raw_codes = [_fresh_recovery_code() for _ in range(RECOVERY_CODE_COUNT)]
        RecoveryCode.objects.bulk_create(
            [RecoveryCode(user=user, code_hash=make_password(_normalize(raw))) for raw in raw_codes]
        )
        record_event(
            user,
            "recovery_codes.generated",
            target_type="recovery_code",
        )

    return raw_codes


def consume_recovery_code(user, raw_code: str) -> bool:
    """Consume one unused recovery code; each works exactly once."""
    code = _normalize(raw_code)
    if not code:
        return False

    with transaction.atomic():
        candidates = RecoveryCode.objects.select_for_update().filter(
            user=user,
            used_at__isnull=True,
        )
        for candidate in candidates:
            if not check_password(code, candidate.code_hash):
                continue
            candidate.used_at = timezone.now()
            candidate.save(update_fields=["used_at"])
            record_event(
                user,
                "recovery_code.used",
                target_type="recovery_code",
                target_id=candidate.pk,
            )
            return True

    return False
