"""Share grants and emergency access lifecycle.

All mutations are journalised; when the audit write fails, the mutation is
rolled back.
"""

from __future__ import annotations

import logging
import secrets
import string
from datetime import timedelta

from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from apps.access.models import (
    DEFAULT_SHARE_TTL,
    EMERGENCY_ACCESS_TTL,
    EmergencyAccess,
    ShareGrant,
)
from apps.accounts.models import User
from apps.audit.services import record_event
from apps.hospitals.models import DoctorProfile
from apps.notifications.services import queue_emergency_access_notification
from apps.patients.models import PatientProfile

logger = logging.getLogger(__name__)

SHARE_CODE_ALPHABET = string.ascii_uppercase + string.digits
SHARE_CODE_LENGTH = 12

#: Upper bound of a share window, to avoid indefinite access.
MAX_SHARE_TTL = timedelta(hours=24)


class ShareError(Exception):
    """Generic share failure: never reveals whether a code exists."""


class EmergencyAccessError(Exception):
    """An emergency access cannot be opened or closed as requested."""


def generate_share_code() -> str:
    """Return a fresh share code, formatted in three groups."""
    raw = "".join(secrets.choice(SHARE_CODE_ALPHABET) for _ in range(SHARE_CODE_LENGTH))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def normalize_share_code(raw_code: str) -> str:
    """Normalise a submitted share code: trimming and upper case."""
    return (raw_code or "").strip().upper()


@transaction.atomic
def create_share_grant(
    patient: PatientProfile,
    *,
    scope: str,
    ttl: timedelta = DEFAULT_SHARE_TTL,
) -> tuple[ShareGrant, str]:
    """Create a share and return its one-time visible code.

    Only the Argon2 hash of the code is stored.
    """
    if scope not in ShareGrant.Scope.values:
        raise ValueError("Unknown share scope.")
    if not timedelta(0) < ttl <= MAX_SHARE_TTL:
        raise ValueError("Invalid share lifetime.")

    raw_code = generate_share_code()
    grant = ShareGrant.objects.create(
        patient=patient,
        code_hash=make_password(normalize_share_code(raw_code)),
        scope=scope,
        expires_at=timezone.now() + ttl,
    )
    record_event(
        patient.user,
        "share.created",
        target_type="share_grant",
        target_id=grant.pk,
    )
    return grant, raw_code


@transaction.atomic
def revoke_share_grant(actor: User, grant: ShareGrant) -> ShareGrant:
    """Revoke a share; only its owner may do so."""
    if grant.patient.user_id != actor.pk:
        raise ShareError("Not the owner of this share.")

    if grant.revoked_at is None:
        grant.revoked_at = timezone.now()
        grant.save(update_fields=["revoked_at"])
        record_event(actor, "share.revoked", target_type="share_grant", target_id=grant.pk)

    return grant


@transaction.atomic
def redeem_share_grant(raw_code: str, doctor: DoctorProfile) -> ShareGrant:
    """Redeem a share code for one doctor.

    The first doctor to redeem the code binds it; another doctor presenting the
    same code is refused. A valid code stays usable until expiry or revocation.
    """
    code = normalize_share_code(raw_code)
    if not code:
        raise ShareError("Invalid or expired share code.")

    candidates = ShareGrant.objects.select_for_update().filter(
        revoked_at__isnull=True,
        expires_at__gt=timezone.now(),
    )

    for grant in candidates:
        if not grant.check_code(code):
            continue
        if grant.doctor_id is not None and grant.doctor_id != doctor.pk:
            raise ShareError("Invalid or expired share code.")
        if grant.doctor_id is None:
            grant.doctor = doctor
            grant.redeemed_at = timezone.now()
            grant.save(update_fields=["doctor", "redeemed_at"])
        record_event(
            doctor.user,
            "share.redeemed",
            target_type="share_grant",
            target_id=grant.pk,
        )
        return grant

    raise ShareError("Invalid or expired share code.")


@transaction.atomic
def create_emergency_access(
    doctor: DoctorProfile,
    patient: PatientProfile,
    *,
    reason: str,
    comment: str = "",
) -> EmergencyAccess:
    """Open a time-limited emergency access, journalised before use."""
    if reason not in EmergencyAccess.Reason.values:
        raise ValueError("Unknown emergency reason.")
    if len(comment) > 500:
        raise ValueError("The comment is too long.")

    now = timezone.now()
    # An expired access no longer counts as open: close it for the history.
    EmergencyAccess.objects.filter(
        doctor=doctor,
        patient=patient,
        ended_at__isnull=True,
        expires_at__lte=now,
    ).update(ended_at=F("expires_at"))

    try:
        with transaction.atomic():
            access = EmergencyAccess.objects.create(
                doctor=doctor,
                patient=patient,
                reason=reason,
                comment=comment,
                expires_at=now + EMERGENCY_ACCESS_TTL,
            )
    except IntegrityError as exc:
        # The partial unique constraint refuses two open accesses at once.
        raise EmergencyAccessError("An emergency access is already open.") from exc

    record_event(
        doctor.user,
        "emergency.started",
        target_type="patient",
        target_id=patient.pk,
    )
    try:
        queue_emergency_access_notification(access)
    except Exception:  # noqa: BLE001 - notification must never block care
        logger.warning("notification.queue_failed")
    return access


@transaction.atomic
def close_emergency_access(actor: User, access: EmergencyAccess) -> EmergencyAccess:
    """Close an access early; the history stays in the table."""
    if access.ended_at is None:
        access.ended_at = timezone.now()
        access.save(update_fields=["ended_at"])
        record_event(
            actor,
            "emergency.ended",
            target_type="patient",
            target_id=access.patient_id,
        )

    return access
