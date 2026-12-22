"""Tests for SMS phone verification services."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.notifications.sms import SmsDeliveryError, SmsNotConfigured, normalize_phone
from apps.patients import phone
from apps.patients.models import PhoneVerificationChallenge
from apps.patients.services import get_or_create_profile

pytestmark = pytest.mark.django_db

PASSWORDS = "fictitious-password-for-tests"
PHONE = "+212612345678"
CODE_PATTERN = re.compile(r"\b(\d{6})\b")


@pytest.fixture
def profile():
    """Return a patient profile with its encrypted data key."""
    user = User.objects.create_user(
        username="fictitious-phone-patient",
        password=PASSWORDS,
        role=User.Role.PATIENT,
    )
    return get_or_create_profile(user)


def fake_sms(calls: list[dict]):
    """Return a fake send_sms recording numbers and bodies, not logging them."""

    def send(to: str, body: str) -> None:
        calls.append({"to": to, "body": body})

    return send


def request_code(monkeypatch, profile, raw: str = "06 12 34 56 78") -> str:
    """Request a code with a fake transport and return the emitted code."""
    calls: list[dict] = []
    monkeypatch.setattr(phone, "send_sms", fake_sms(calls))
    phone.request_verification_code(profile, raw)
    assert len(calls) == 1
    assert calls[0]["to"] == normalize_phone(raw)
    match = CODE_PATTERN.search(calls[0]["body"])
    assert match is not None
    return match.group(1)


def test_status_starts_unconfigured(profile) -> None:
    """A fresh patient has no phone and SMS notifications disabled."""
    assert phone.phone_status(profile) == {
        "phone_configured": False,
        "phone_masked": "",
        "phone_verified": False,
        "sms_notifications_enabled": False,
    }


def test_request_and_verify_encrypts_phone_and_code(profile, monkeypatch) -> None:
    """The code is hashed, the phone encrypted and verification stores them."""
    code = request_code(monkeypatch, profile)

    challenge = PhoneVerificationChallenge.objects.get(patient=profile)
    assert not challenge.consumed_at
    assert code not in challenge.code_hash
    assert challenge.code_hash.startswith("argon2")
    assert "612345678" not in challenge.encrypted_phone
    assert challenge.encrypted_phone.startswith("v1:")
    assert not profile.encrypted_phone
    assert profile.phone_verified_at is None

    assert phone.verify_phone(profile, code) == PHONE

    profile.refresh_from_db()
    challenge.refresh_from_db()
    assert profile.phone_verified_at is not None
    assert profile.encrypted_phone.startswith("v1:")
    assert "612345678" not in profile.encrypted_phone
    assert "612345678" not in challenge.encrypted_phone
    assert challenge.consumed_at is not None
    assert challenge.encrypted_phone == ""
    assert phone.decrypt_phone(profile) == PHONE
    assert phone.phone_status(profile) == {
        "phone_configured": True,
        "phone_masked": "+212•••••••78",
        "phone_verified": True,
        "sms_notifications_enabled": False,
    }
    assert AuditLog.objects.filter(action="phone.verified").count() == 1


def test_mask_phone_hides_most_digits() -> None:
    """Only the prefix and last two digits remain visible."""
    assert phone.mask_phone(PHONE) == "+212•••••••78"
    assert phone.mask_phone("1234") == "••••"


def test_invalid_phone_is_refused(profile, monkeypatch) -> None:
    """A malformed number is rejected before any challenge or SMS."""
    monkeypatch.setattr(
        phone,
        "send_sms",
        lambda to, body: pytest.fail("No SMS must be sent for an invalid number."),
    )

    with pytest.raises(phone.PhoneVerificationError):
        phone.request_verification_code(profile, "not-a-number")

    assert not PhoneVerificationChallenge.objects.exists()


def test_wrong_code_locks_challenge_after_five_attempts(profile, monkeypatch) -> None:
    """Five wrong submissions consume the challenge and refuse the right code."""
    code = request_code(monkeypatch, profile)
    wrong = "000000" if code != "000000" else "111111"

    for _ in range(phone.OTP_MAX_ATTEMPTS):
        with pytest.raises(phone.PhoneVerificationError):
            phone.verify_phone(profile, wrong)

    challenge = PhoneVerificationChallenge.objects.get(patient=profile)
    assert challenge.consumed_at is not None
    assert challenge.encrypted_phone == ""

    with pytest.raises(phone.PhoneVerificationError):
        phone.verify_phone(profile, code)

    profile.refresh_from_db()
    assert profile.phone_verified_at is None


def test_expired_code_is_refused(profile, monkeypatch) -> None:
    """An expired challenge cannot verify the phone."""
    code = request_code(monkeypatch, profile)
    PhoneVerificationChallenge.objects.filter(patient=profile).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )

    with pytest.raises(phone.PhoneVerificationError):
        phone.verify_phone(profile, code)


def test_new_request_invalidates_the_previous_code(profile, monkeypatch) -> None:
    """Requesting a second code invalidates the first one."""
    first_code = request_code(monkeypatch, profile, "0612345678")
    second_code = request_code(monkeypatch, profile, "0700000000")

    if first_code != second_code:
        with pytest.raises(phone.PhoneVerificationError):
            phone.verify_phone(profile, first_code)

    assert phone.verify_phone(profile, second_code) == "+212700000000"


def test_sms_failure_consumes_challenge_and_stores_nothing(profile, monkeypatch) -> None:
    """A transport failure leaves no usable code and no stored number."""

    def failing(to: str, body: str) -> None:
        raise SmsDeliveryError("fictitious outage")

    monkeypatch.setattr(phone, "send_sms", failing)

    with pytest.raises(phone.PhoneVerificationUnavailable):
        phone.request_verification_code(profile, "0612345678")

    assert not PhoneVerificationChallenge.objects.filter(consumed_at__isnull=True).exists()
    profile.refresh_from_db()
    assert not profile.encrypted_phone
    assert profile.phone_verified_at is None


def test_unconfigured_sms_is_reported_as_unavailable(profile) -> None:
    """Without a provider the code is not sent and no challenge stays active."""

    def not_configured(to: str, body: str) -> None:
        raise SmsNotConfigured("fictitious missing provider")

    with pytest.raises(phone.PhoneVerificationUnavailable):
        phone.request_verification_code(profile, "0612345678")

    assert not PhoneVerificationChallenge.objects.filter(consumed_at__isnull=True).exists()


def test_enable_sms_requires_a_verified_phone(profile) -> None:
    """SMS notifications cannot be turned on before verification."""
    with pytest.raises(phone.PhoneVerificationError):
        phone.set_sms_notifications(profile, True)

    profile.refresh_from_db()
    assert profile.sms_notifications_enabled is False


def test_enable_then_disable_sms_is_audited(profile, monkeypatch) -> None:
    """Turning SMS notifications on and off is journalised."""
    code = request_code(monkeypatch, profile)
    phone.verify_phone(profile, code)

    phone.set_sms_notifications(profile, True)
    profile.refresh_from_db()
    assert profile.sms_notifications_enabled is True

    phone.set_sms_notifications(profile, False)
    profile.refresh_from_db()
    assert profile.sms_notifications_enabled is False
    assert AuditLog.objects.filter(action="phone.sms_enabled").count() == 1
    assert AuditLog.objects.filter(action="phone.sms_disabled").count() == 1


def test_changing_number_turns_sms_off(profile, monkeypatch) -> None:
    """Verifying a different phone number requires enabling SMS again."""
    phone.verify_phone(profile, request_code(monkeypatch, profile, "0612345678"))
    phone.set_sms_notifications(profile, True)

    phone.verify_phone(profile, request_code(monkeypatch, profile, "0700000000"))

    profile.refresh_from_db()
    assert phone.decrypt_phone(profile) == "+212700000000"
    assert profile.sms_notifications_enabled is False


def test_verification_sms_uses_the_patient_language(profile, monkeypatch) -> None:
    """The one-time code message follows the stored account language."""
    user = profile.user
    user.language = User.Language.ARABIC
    user.save(update_fields=["language"])
    calls: list[dict] = []
    monkeypatch.setattr(phone, "send_sms", fake_sms(calls))

    phone.request_verification_code(profile, "06 12 34 56 78")

    assert len(calls) == 1
    assert "رمز التحقق" in calls[0]["body"]
    assert "verification code" not in calls[0]["body"]
    assert CODE_PATTERN.search(calls[0]["body"]) is not None
