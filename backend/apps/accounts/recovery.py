"""Account recovery when every factor is lost (AUTH-05).

Flow: the patient files a request, a super administrator decides it after a
human check, and the reset link only works 48 hours after the request. No
administrator ever sees medical data, and the API answers the same way
whether an address has an account or not.
"""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta
from urllib.parse import quote

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core import signing
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone
from django.utils.translation import gettext

from apps.accounts.language import activate_language
from apps.accounts.models import AccountRecoveryRequest, DeviceSession, User
from apps.accounts.registration import normalize_email
from apps.accounts.services import generate_recovery_codes
from apps.audit.services import record_event
from apps.notifications.sms import SmsError, send_sms

logger = logging.getLogger(__name__)

#: Safety delay between the request and the reset.
RECOVERY_DELAY = timedelta(hours=48)

#: Lifetime of the emailed reset link once the request is approved.
RECOVERY_TOKEN_MAX_AGE = 7 * 24 * 60 * 60
RECOVERY_TOKEN_SALT = "accounts.account-recovery"


class RecoveryError(Exception):
    """The recovery operation is refused; the message stays generic."""


class RecoveryStateError(RecoveryError):
    """The request is not in a state that allows this operation."""


class RecoveryDelayError(RecoveryError):
    """The 48-hour safety delay has not elapsed yet."""


class RecoveryTokenError(RecoveryError):
    """The reset token is unknown, expired or already used."""


class RecoveryPasswordError(RecoveryError):
    """The new password fails the password policy."""

    def __init__(self, messages: list[str]) -> None:
        """Keep the validator messages for the 400 answer."""
        super().__init__("Invalid password.")
        self.messages = messages


def _new_reference() -> str:
    """Return an opaque reference the patient can quote to support."""
    return secrets.token_hex(6).upper()


def eligible_at(request: AccountRecoveryRequest) -> datetime:
    """Return the moment the reset becomes possible."""
    return request.requested_at + RECOVERY_DELAY


def make_recovery_token(request: AccountRecoveryRequest) -> str:
    """Sign the request id and owner into a reset token."""
    return signing.dumps(
        {"rid": request.pk, "uid": request.user_id},
        salt=RECOVERY_TOKEN_SALT,
        compress=True,
    )


def _recovery_link(token: str) -> str:
    """Build the frontend link carrying the token."""
    base = (settings.FRONTEND_BASE_URL or "").rstrip("/")
    return f"{base}/recover-account?token={quote(token, safe='')}"


def _safe_send(subject: str, body: str, recipient: str) -> bool:
    """Send a notice without ever leaking a transport failure."""
    try:
        send_mail(
            subject,
            body,
            settings.DEFAULT_FROM_EMAIL,
            [recipient],
            fail_silently=False,
        )
    except Exception:  # noqa: BLE001 - best effort, log without content
        logger.warning("auth.recovery_email_failed")
        return False
    return True


def _safe_send_sms(user: User, body: str) -> bool:
    """Send a notice to the verified phone, without letting failures leak."""
    from apps.patients.models import PatientProfile  # local: keep app layers apart
    from apps.patients.phone import PhoneVerificationError, decrypt_phone

    profile = PatientProfile.objects.filter(user=user).first()
    if profile is None or not profile.encrypted_phone or profile.phone_verified_at is None:
        return False
    try:
        phone = decrypt_phone(profile)
    except PhoneVerificationError:
        logger.warning("auth.recovery_sms_unreadable")
        return False
    try:
        send_sms(phone, body)
    except SmsError:
        logger.warning("auth.recovery_sms_failed")
        return False
    return True


def _notify_requested(request: AccountRecoveryRequest) -> bool:
    """Tell the patient a request exists and nothing happens at once."""
    with activate_language(request.user):
        subject = gettext("APE-scours account recovery request")
        body = gettext(
            "A recovery request was filed for your account (reference "
            "%(reference)s). A human check is required and access is only "
            "restored 48 hours after the request. If you did not ask for "
            "this, sign in and change your password."
        ) % {"reference": request.reference}
        sms_body = gettext(
            "APE-scours: a recovery request was filed for your account "
            "(reference %(reference)s). Access is only restored 48 hours "
            "after a human check. If you did not ask for this, secure your "
            "account."
        ) % {"reference": request.reference}
    sent = _safe_send(subject, body, request.user.email)
    _safe_send_sms(request.user, sms_body)
    return sent


def _notify_approved(request: AccountRecoveryRequest) -> bool:
    """Send the reset link, usable once the safety delay has elapsed."""
    with activate_language(request.user):
        subject = gettext("APE-scours account recovery approved")
        body = gettext(
            "Your recovery request %(reference)s was approved. The link below "
            "only works once 48 hours have passed since your request, and "
            "until %(days)s days after this message: %(link)s"
        ) % {
            "reference": request.reference,
            "days": RECOVERY_TOKEN_MAX_AGE // (24 * 60 * 60),
            "link": _recovery_link(make_recovery_token(request)),
        }
        sms_body = gettext(
            "APE-scours: your recovery request %(reference)s was approved. "
            "Check your email for the reset link; it works after 48 hours."
        ) % {"reference": request.reference}
    sent = _safe_send(subject, body, request.user.email)
    _safe_send_sms(request.user, sms_body)
    return sent


def _notify_rejected(request: AccountRecoveryRequest) -> bool:
    """Tell the patient the request was refused, without details."""
    with activate_language(request.user):
        subject = gettext("APE-scours account recovery refused")
        body = gettext(
            "Your recovery request %(reference)s was refused. If you think "
            "this is a mistake, contact the platform support."
        ) % {"reference": request.reference}
        sms_body = gettext(
            "APE-scours: your recovery request %(reference)s was refused. "
            "Contact the platform support if you think this is a mistake."
        ) % {"reference": request.reference}
    sent = _safe_send(subject, body, request.user.email)
    _safe_send_sms(request.user, sms_body)
    return sent


def _notify_completed(user: User) -> bool:
    """Warn the owner once the password has been reset."""
    with activate_language(user):
        subject = gettext("APE-scours password reset")
        body = gettext(
            "The password of your account was reset after an account recovery. "
            "All devices were signed out and new recovery codes were issued. "
            "If you did not do this, contact the platform support immediately."
        )
        sms_body = gettext(
            "APE-scours: your password was reset after an account recovery. "
            "All devices were signed out and new recovery codes were issued. "
            "If you did not do this, contact support immediately."
        )
    sent = _safe_send(subject, body, user.email)
    _safe_send_sms(user, sms_body)
    return sent


def request_recovery(email: str) -> AccountRecoveryRequest | None:
    """File a recovery request, without revealing whether the account exists."""
    normalized = normalize_email(email)
    user = (
        User.objects.filter(is_active=True)
        .filter(Q(username__iexact=normalized) | Q(email__iexact=normalized))
        .first()
    )
    if user is None:
        return None

    with transaction.atomic():
        locked = User.objects.select_for_update().filter(pk=user.pk).first()
        if locked is None:
            return None
        existing = AccountRecoveryRequest.objects.filter(
            user=locked,
            status__in=[
                AccountRecoveryRequest.Status.PENDING,
                AccountRecoveryRequest.Status.APPROVED,
            ],
        ).first()
        if existing is not None:
            return existing

        request = AccountRecoveryRequest.objects.create(
            user=locked,
            reference=_new_reference(),
        )
        record_event(
            locked,
            "auth.recovery_requested",
            target_type="account_recovery",
            target_id=request.pk,
        )

    _notify_requested(request)
    return request


def pending_recovery_requests() -> QuerySet[AccountRecoveryRequest]:
    """Return requests awaiting a human decision or the safety delay."""
    return AccountRecoveryRequest.objects.select_related("user", "decided_by").filter(
        status__in=[
            AccountRecoveryRequest.Status.PENDING,
            AccountRecoveryRequest.Status.APPROVED,
        ]
    )


def decide_recovery(
    request_id: int,
    admin: User,
    *,
    approve: bool,
    note: str = "",
) -> tuple[AccountRecoveryRequest, bool]:
    """Approve or reject a pending request; return the row and mail status."""
    with transaction.atomic():
        request = (
            AccountRecoveryRequest.objects.select_for_update()
            .select_related("user")
            .filter(pk=request_id)
            .first()
        )
        if request is None or request.status != AccountRecoveryRequest.Status.PENDING:
            raise RecoveryStateError("Unknown or already decided request.")

        request.status = (
            AccountRecoveryRequest.Status.APPROVED
            if approve
            else AccountRecoveryRequest.Status.REJECTED
        )
        request.decided_at = timezone.now()
        request.decided_by = admin
        request.decision_note = note[:500]
        request.save(update_fields=["status", "decided_at", "decided_by", "decision_note"])
        record_event(
            admin,
            "auth.recovery_approved" if approve else "auth.recovery_rejected",
            target_type="account_recovery",
            target_id=request.pk,
        )

    sent = _notify_approved(request) if approve else _notify_rejected(request)
    return request, sent


def complete_recovery(token: str, new_password: str) -> tuple[User, list[str]]:
    """Reset the password once the approved token and delay are valid.

    Returns the user and ten fresh recovery codes, shown only once.
    """
    try:
        payload = signing.loads(
            token,
            salt=RECOVERY_TOKEN_SALT,
            max_age=RECOVERY_TOKEN_MAX_AGE,
        )
    except (signing.BadSignature, signing.SignatureExpired) as exc:
        raise RecoveryTokenError("Invalid or expired token.") from exc

    if not isinstance(payload, dict):
        raise RecoveryTokenError("Invalid token.")

    with transaction.atomic():
        request = (
            AccountRecoveryRequest.objects.select_for_update()
            .select_related("user")
            .filter(
                pk=payload.get("rid"),
                user_id=payload.get("uid"),
            )
            .first()
        )
        if request is None or request.status != AccountRecoveryRequest.Status.APPROVED:
            raise RecoveryTokenError("Invalid or expired token.")

        now = timezone.now()
        if now < eligible_at(request):
            raise RecoveryDelayError("Recovery is not available yet.")

        user = request.user
        try:
            validate_password(new_password, user)
        except DjangoValidationError as exc:
            raise RecoveryPasswordError(list(exc.messages)) from exc

        user.set_password(new_password)
        user.save(update_fields=["password"])
        DeviceSession.objects.filter(
            user=user,
            revoked_at__isnull=True,
        ).update(revoked_at=now)
        codes = generate_recovery_codes(user)
        request.status = AccountRecoveryRequest.Status.COMPLETED
        request.completed_at = now
        request.save(update_fields=["status", "completed_at"])
        record_event(
            user,
            "auth.recovery_completed",
            target_type="account_recovery",
            target_id=request.pk,
        )

    _notify_completed(user)
    return user, codes
