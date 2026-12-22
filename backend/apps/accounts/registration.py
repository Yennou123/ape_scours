"""Patient self-registration with email verification (AUTH-01).

The account is created inactive; a signed token valid for 24 hours, sent
by email, activates it. Responses never reveal whether an address already
has an account.
"""

from __future__ import annotations

import logging
from urllib.parse import quote

from django.conf import settings
from django.core import signing
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext

from apps.accounts.language import activate_language
from apps.accounts.models import User
from apps.audit.services import record_event

logger = logging.getLogger(__name__)

EMAIL_TOKEN_SALT = "accounts.email-verification"
EMAIL_TOKEN_MAX_AGE = 24 * 60 * 60


class RegistrationError(Exception):
    """The registration request cannot be fulfilled."""


class VerificationError(Exception):
    """The verification token is invalid, expired or mismatched."""


def normalize_email(email: str) -> str:
    """Normalise an address to its storage form."""
    return (email or "").strip().lower()


def make_verification_token(user: User) -> str:
    """Sign the user id and address into a single-use link token."""
    return signing.dumps(
        {"uid": user.pk, "email": user.email},
        salt=EMAIL_TOKEN_SALT,
        compress=True,
    )


def _verification_link(token: str) -> str:
    """Build the frontend link carrying the token."""
    base = (settings.FRONTEND_BASE_URL or "").rstrip("/")
    return f"{base}/verify-email?token={quote(token, safe='')}"


def send_verification_email(user: User) -> None:
    """Send the activation link in the pending account language."""
    link = _verification_link(make_verification_token(user))
    with activate_language(user):
        subject = gettext("Activate your APE-scours account")
        body = gettext("Open this link within 24 hours to activate your account: %(link)s") % {
            "link": link
        }
    send_mail(
        subject,
        body,
        settings.DEFAULT_FROM_EMAIL,
        [user.email],
        fail_silently=False,
    )


def _send_duplicate_notice(user: User) -> None:
    """Warn the real owner in their language without revealing the account."""
    try:
        with activate_language(user):
            subject = gettext("APE-scours registration attempt")
            body = gettext(
                "Someone tried to register with this address. If it was you, "
                "sign in or recover your account instead; otherwise ignore "
                "this message."
            )
        send_mail(
            subject,
            body,
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
            fail_silently=False,
        )
    except Exception:  # noqa: BLE001 - best effort, never leak the failure
        logger.warning("auth.registration_notice_failed")


def register_patient(email: str, password: str) -> User | None:
    """Create an inactive patient, or return ``None`` for a duplicate.

    The email is sent inside the transaction: if it cannot be delivered,
    no half-created account is left behind.
    """
    normalized = normalize_email(email)
    existing = User.objects.filter(username__iexact=normalized).first()
    if existing is not None:
        _send_duplicate_notice(existing)
        return None

    try:
        with transaction.atomic():
            user = User.objects.create_user(
                username=normalized,
                email=normalized,
                password=password,
                role=User.Role.PATIENT,
                is_active=False,
            )
            record_event(user, "auth.registered", target_type="auth")
            send_verification_email(user)
    except IntegrityError:
        # Concurrent registration of the same address.
        return None

    return user


def verify_email_token(token: str) -> User:
    """Activate the account bound to a valid token; idempotent."""
    try:
        payload = signing.loads(
            token,
            salt=EMAIL_TOKEN_SALT,
            max_age=EMAIL_TOKEN_MAX_AGE,
        )
    except (signing.BadSignature, signing.SignatureExpired) as exc:
        raise VerificationError("Invalid or expired token.") from exc

    if not isinstance(payload, dict):
        raise VerificationError("Invalid token.")

    user = User.objects.filter(
        pk=payload.get("uid"),
        email=payload.get("email"),
    ).first()
    if user is None:
        raise VerificationError("Invalid token.")

    if user.email_verified_at is not None:
        return user

    with transaction.atomic():
        user.is_active = True
        user.email_verified_at = timezone.now()
        user.save(update_fields=["is_active", "email_verified_at"])
        record_event(user, "auth.email_verified", target_type="auth")
    return user


def resend_verification(email: str) -> None:
    """Send a fresh link to a pending account, silently ignoring the rest."""
    user = User.objects.filter(
        username__iexact=normalize_email(email),
        email_verified_at__isnull=True,
        is_active=False,
    ).first()
    if user is None:
        return

    try:
        send_verification_email(user)
    except Exception:  # noqa: BLE001 - the API answer must stay generic
        logger.warning("auth.resend_verification_failed")
