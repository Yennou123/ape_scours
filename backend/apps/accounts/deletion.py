"""Patient account deletion requests (PAT-05).

Filing a request is idempotent: a second filing returns the pending request
instead of creating a duplicate. Nothing is deleted here; an administrator
processes the request later. The audit entry is written in the same
transaction, so a request that cannot be journalled is rolled back.
"""

from __future__ import annotations

import secrets

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.models import AccountDeletionRequest
from apps.audit.api import record_access
from apps.notifications.services import queue_deletion_decision_notification

#: Maximum length of the optional free-text reason.
MAX_REASON_LENGTH = 500

#: Maximum length of a super administrator's decision note.
MAX_DECISION_NOTE_LENGTH = 500

ACTION_REQUESTED = "patient.deletion_requested"
ACTION_APPROVED = "account.deletion_approved"
ACTION_REJECTED = "account.deletion_rejected"
ACTION_COMPLETED = "account.deletion_completed"
TARGET_TYPE = "account_deletion_request"


class DeletionRequestError(Exception):
    """The deletion request payload is invalid."""


class DeletionStateError(Exception):
    """The deletion request is unknown or not in a state allowing this operation."""


def _new_reference() -> str:
    """Return an opaque reference the patient can quote to support."""
    return secrets.token_hex(6).upper()


def pending_deletion_request(user) -> AccountDeletionRequest | None:
    """Return the user's pending deletion request, if any."""
    return AccountDeletionRequest.objects.filter(
        user=user,
        status=AccountDeletionRequest.Status.PENDING,
    ).first()


def latest_deletion_request(user) -> AccountDeletionRequest | None:
    """Return the most recent deletion request of the user, whatever its state."""
    return AccountDeletionRequest.objects.filter(user=user).first()


def file_deletion_request(
    user,
    reason: str = "",
) -> tuple[AccountDeletionRequest, bool]:
    """Record one active deletion request; return it and whether it is new."""
    cleaned = (reason or "").strip()
    if len(cleaned) > MAX_REASON_LENGTH:
        raise DeletionRequestError("The reason is too long.")

    try:
        with transaction.atomic():
            existing = (
                AccountDeletionRequest.objects.select_for_update()
                .filter(user=user, status=AccountDeletionRequest.Status.PENDING)
                .first()
            )
            if existing is not None:
                return existing, False

            row = AccountDeletionRequest.objects.create(
                user=user,
                reference=_new_reference(),
                reason=cleaned,
            )
            record_access(
                user,
                ACTION_REQUESTED,
                target_type=TARGET_TYPE,
                target_id=str(row.pk),
            )
            return row, True
    except IntegrityError:
        # A concurrent filing won the race: reuse its pending request.
        existing = pending_deletion_request(user)
        if existing is not None:
            return existing, False
        raise


def deletion_requests():
    """Return every deletion request, newest first, for the super administrator."""
    return AccountDeletionRequest.objects.select_related("user", "decided_by")


def decide_deletion_request(
    request_id: int,
    admin,
    *,
    approve: bool,
    note: str = "",
) -> AccountDeletionRequest:
    """Approve or reject a pending request; nothing is deleted yet."""
    cleaned = (note or "").strip()[:MAX_DECISION_NOTE_LENGTH]

    with transaction.atomic():
        row = (
            AccountDeletionRequest.objects.select_for_update()
            .select_related("user")
            .filter(
                pk=request_id,
                status=AccountDeletionRequest.Status.PENDING,
                user__isnull=False,
            )
            .first()
        )
        if row is None:
            raise DeletionStateError("Unknown or already decided request.")

        row.status = (
            AccountDeletionRequest.Status.APPROVED
            if approve
            else AccountDeletionRequest.Status.REJECTED
        )
        row.decided_at = timezone.now()
        row.decided_by = admin
        row.decision_note = cleaned
        row.save(update_fields=["status", "decided_at", "decided_by", "decision_note"])
        record_access(
            admin,
            ACTION_APPROVED if approve else ACTION_REJECTED,
            target_type=TARGET_TYPE,
            target_id=str(row.pk),
        )
        queue_deletion_decision_notification(row)
    return row


def execute_deletion_request(request_id: int, admin) -> AccountDeletionRequest:
    """Delete the account and all its medical data once the request is approved.

    The request row is kept as a completed record with its user link cleared.
    The audit log is append-only and survives the deletion with its actor
    snapshot; the deleted patient's emergency access rows are removed too,
    because they are protected against cascade deletion.
    """
    from apps.access.models import EmergencyAccess  # local: keep app layers apart

    with transaction.atomic():
        row = (
            AccountDeletionRequest.objects.select_for_update()
            .select_related("user")
            .filter(
                pk=request_id,
                status=AccountDeletionRequest.Status.APPROVED,
                user__isnull=False,
            )
            .first()
        )
        if row is None:
            raise DeletionStateError("Unknown or not approved request.")

        user = row.user
        row.status = AccountDeletionRequest.Status.COMPLETED
        row.completed_at = timezone.now()
        row.user = None
        row.save(update_fields=["status", "completed_at", "user"])
        record_access(
            admin,
            ACTION_COMPLETED,
            target_type=TARGET_TYPE,
            target_id=str(row.pk),
        )

        EmergencyAccess.objects.filter(patient__user=user).delete()
        user.delete()
    return row
