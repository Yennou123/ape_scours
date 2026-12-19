"""Patient account deletion requests (PAT-05).

Filing a request is idempotent: a second filing returns the pending request
instead of creating a duplicate. Nothing is deleted here; an administrator
processes the request later. The audit entry is written in the same
transaction, so a request that cannot be journalled is rolled back.
"""

from __future__ import annotations

import secrets

from django.db import IntegrityError, transaction

from apps.accounts.models import AccountDeletionRequest
from apps.audit.api import record_access

#: Maximum length of the optional free-text reason.
MAX_REASON_LENGTH = 500

ACTION_REQUESTED = "patient.deletion_requested"
TARGET_TYPE = "account_deletion_request"


class DeletionRequestError(Exception):
    """The deletion request payload is invalid."""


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
