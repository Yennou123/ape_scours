"""Patient phone number verification by SMS one-time code (PAT-09).

The phone number is encrypted with the patient's data key before storage and
the one-time code is stored hashed with Argon2. No phone number and no code is
ever logged. SMS transport failures are reported as generic errors so the
API never reveals provider details.
"""

from __future__ import annotations

import logging
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils import timezone, translation
from django.utils.translation import gettext

from apps.accounts.language import language_for
from apps.audit.services import record_event
from apps.notifications.sms import (
    SmsError,
    SmsInvalidNumber,
    normalize_phone,
    send_sms,
)
from apps.patients import crypto
from apps.patients.models import PatientProfile, PhoneVerificationChallenge

logger = logging.getLogger(__name__)

#: Length of the numeric one-time code.
OTP_LENGTH = 6

#: How long a one-time code remains usable.
OTP_VALIDITY = timedelta(minutes=10)

#: Wrong submissions before a challenge is invalidated.
OTP_MAX_ATTEMPTS = 5


class PhoneVerificationError(Exception):
    """The phone number or the one-time code is invalid or expired."""


class PhoneVerificationUnavailable(PhoneVerificationError):
    """The SMS transport is not configured or could not deliver the code."""


def build_phone_aad(profile: PatientProfile) -> bytes:
    """Bind the stored phone ciphertext to its patient and field."""
    return crypto.build_aad("patient", profile.pk, "phone")


def build_challenge_aad(profile: PatientProfile, uid) -> bytes:
    """Bind a challenge ciphertext to its patient and challenge."""
    return crypto.build_aad("patient", profile.pk, "phone_challenge", uid, "phone")


def _encrypt_phone(profile: PatientProfile, phone: str) -> str:
    """Encrypt a validated E.164 phone number with the patient's data key."""
    return crypto.encrypt_json(
        profile.get_data_key(),
        {"phone": phone},
        aad=build_phone_aad(profile),
    )


def decrypt_phone(profile: PatientProfile) -> str:
    """Return the patient's stored E.164 number, or an empty string."""
    if not profile.encrypted_phone:
        return ""
    try:
        data = crypto.decrypt_json(
            profile.get_data_key(),
            profile.encrypted_phone,
            aad=build_phone_aad(profile),
        )
    except crypto.EncryptionError as exc:
        raise PhoneVerificationError("Stored phone number is unreadable.") from exc
    phone = data.get("phone")
    if not isinstance(phone, str) or not phone:
        raise PhoneVerificationError("Stored phone number is invalid.")
    return phone


def mask_phone(phone: str) -> str:
    """Return a display form that hides most of the number."""
    if len(phone) <= 4:
        return "•" * len(phone)
    hidden = "•" * max(0, len(phone) - 6)
    return f"{phone[:4]}{hidden}{phone[-2:]}"


def phone_status(profile: PatientProfile) -> dict[str, object]:
    """Return the non-sensitive SMS state of the patient's profile."""
    phone = decrypt_phone(profile)
    verified = bool(phone and profile.phone_verified_at)
    return {
        "phone_configured": bool(phone),
        "phone_masked": mask_phone(phone) if phone else "",
        "phone_verified": verified,
        "sms_notifications_enabled": bool(verified and profile.sms_notifications_enabled),
    }


def _deliver_code(phone: str, code: str, language: str = "fr") -> None:
    """Send the one-time code in the patient's language; never log it."""
    with translation.override(language):
        body = gettext(
            "Your APE-scours verification code is %(code)s. "
            "It expires in 10 minutes. Never share it."
        ) % {"code": code}
        send_sms(phone, body)


def request_verification_code(profile: PatientProfile, raw_phone: str) -> None:
    """Create a fresh challenge and send its code to the requested number.

    Any previous pending challenge of the patient is invalidated first. When
    the SMS transport fails, the pending challenge is consumed and removed
    from use so no stale code remains valid.
    """
    try:
        phone = normalize_phone(raw_phone)
    except SmsInvalidNumber as exc:
        raise PhoneVerificationError("The phone number is invalid.") from exc

    code = f"{secrets.randbelow(10**OTP_LENGTH):0{OTP_LENGTH}d}"
    now = timezone.now()
    with transaction.atomic():
        PhoneVerificationChallenge.objects.filter(
            patient=profile,
            consumed_at__isnull=True,
        ).update(consumed_at=now, encrypted_phone="")
        challenge = PhoneVerificationChallenge(
            patient=profile,
            code_hash=make_password(code),
            expires_at=now + OTP_VALIDITY,
        )
        challenge.encrypted_phone = crypto.encrypt_json(
            profile.get_data_key(),
            {"phone": phone},
            aad=build_challenge_aad(profile, challenge.uid),
        )
        challenge.save()

    try:
        _deliver_code(phone, code, language_for(profile.user))
    except SmsError as exc:
        PhoneVerificationChallenge.objects.filter(pk=challenge.pk).update(
            consumed_at=timezone.now(),
            encrypted_phone="",
        )
        logger.warning("phone.otp_delivery_failed")
        raise PhoneVerificationUnavailable("SMS delivery is unavailable.") from exc


def verify_phone(profile: PatientProfile, code: str) -> str:
    """Check a one-time code, store the verified phone and return it.

    Five wrong submissions invalidate the challenge. A changed number turns
    SMS notifications off until the patient enables them again. Failures are
    raised after the transaction commits so wrong attempts are persisted.
    """
    now = timezone.now()
    verified_phone = ""
    failure: PhoneVerificationError | None = None
    with transaction.atomic():
        challenge = (
            PhoneVerificationChallenge.objects.select_for_update()
            .filter(patient=profile, consumed_at__isnull=True)
            .order_by("-created_at", "-id")
            .first()
        )
        if (
            challenge is None
            or now >= challenge.expires_at
            or challenge.attempts >= OTP_MAX_ATTEMPTS
        ):
            failure = PhoneVerificationError("The code is invalid or expired.")
        else:
            challenge.attempts += 1
            data: dict[str, object] | None = None
            if code and check_password(code, challenge.code_hash):
                try:
                    data = crypto.decrypt_json(
                        profile.get_data_key(),
                        challenge.encrypted_phone,
                        aad=build_challenge_aad(profile, challenge.uid),
                    )
                except crypto.EncryptionError:
                    data = None

            phone = data.get("phone") if data is not None else None
            if not isinstance(phone, str) or not phone:
                if challenge.attempts >= OTP_MAX_ATTEMPTS:
                    challenge.consumed_at = now
                    challenge.encrypted_phone = ""
                challenge.save(update_fields=["attempts", "consumed_at", "encrypted_phone"])
                failure = PhoneVerificationError("The code is invalid or expired.")
            else:
                previous = decrypt_phone(profile)
                if previous and previous != phone:
                    profile.sms_notifications_enabled = False
                profile.encrypted_phone = _encrypt_phone(profile, phone)
                profile.phone_verified_at = now
                profile.save(
                    update_fields=[
                        "encrypted_phone",
                        "phone_verified_at",
                        "sms_notifications_enabled",
                        "updated_at",
                    ]
                )
                challenge.consumed_at = now
                challenge.encrypted_phone = ""
                challenge.save(update_fields=["attempts", "consumed_at", "encrypted_phone"])
                record_event(
                    profile.user,
                    "phone.verified",
                    target_type="patient",
                    target_id=profile.pk,
                )
                verified_phone = phone

    if failure is not None:
        raise failure
    return verified_phone


def set_sms_notifications(profile: PatientProfile, enabled: bool) -> None:
    """Turn SMS notifications on or off for a verified phone number."""
    if enabled:
        if not (profile.phone_verified_at and profile.encrypted_phone):
            raise PhoneVerificationError("Verify a phone number first.")
        if not profile.sms_notifications_enabled:
            profile.sms_notifications_enabled = True
            profile.save(update_fields=["sms_notifications_enabled", "updated_at"])
            record_event(
                profile.user,
                "phone.sms_enabled",
                target_type="patient",
                target_id=profile.pk,
            )
        return

    if profile.sms_notifications_enabled:
        profile.sms_notifications_enabled = False
        profile.save(update_fields=["sms_notifications_enabled", "updated_at"])
        record_event(
            profile.user,
            "phone.sms_disabled",
            target_type="patient",
            target_id=profile.pk,
        )
