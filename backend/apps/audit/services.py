"""Write and verify the append-only, hash-chained audit log.

``QuerySet.update()`` and ``QuerySet.delete()`` bypass the model guards on
purpose: database-level enforcement (revoking UPDATE and DELETE for the
application role) is a separate deployment step.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.db import connection, transaction
from django.utils import timezone

from apps.audit.models import GENESIS_HASH, AuditLog

if TYPE_CHECKING:
    from apps.accounts.models import User

MAX_FIELD_LENGTH = 64

#: Hashed fields, in a fixed order. Changing this list invalidates the chain.
HASHED_FIELDS = (
    "prev_hash",
    "created_at",
    "actor_id",
    "actor_role",
    "action",
    "target_type",
    "target_id",
    "metadata",
)


@dataclass(frozen=True)
class ChainBreach:
    """First entry that breaks the hash chain."""

    entry_id: int
    reason: str


def compute_entry_hash(entry: AuditLog, prev_hash: str) -> str:
    """Return the entry hash, computed from a canonical payload."""
    payload = {
        "prev_hash": prev_hash,
        "created_at": entry.created_at.isoformat(),
        "actor_id": entry.actor_id,
        "actor_role": entry.actor_role,
        "action": entry.action,
        "target_type": entry.target_type,
        "target_id": entry.target_id,
        "metadata": entry.metadata,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record_event(
    actor: User,
    action: str,
    *,
    target_type: str = "",
    target_id: str | int = "",
    metadata: dict[str, Any] | None = None,
) -> AuditLog:
    """Append one entry to the chain and return it.

    Raises ``ValueError`` when the actor or the action is missing, so a
    caller can never write an unattributed entry. Any database error
    propagates: the caller must refuse the access if the write fails.
    """
    if actor is None or actor.pk is None:
        raise ValueError("An audit entry requires a persisted actor.")
    if not isinstance(action, str) or not action.strip():
        raise ValueError("An audit entry requires a non-empty action.")

    with transaction.atomic():
        last_entries = AuditLog.objects.order_by("-id")
        if connection.features.has_select_for_update:
            # Serialises concurrent appenders on PostgreSQL.
            last_entries = last_entries.select_for_update()
        last = last_entries.first()
        prev_hash = last.entry_hash if last is not None else GENESIS_HASH

        entry = AuditLog(
            created_at=timezone.now(),
            actor_id=actor.pk,
            actor_role=getattr(actor, "role", "") or "",
            action=action.strip()[:MAX_FIELD_LENGTH],
            target_type=str(target_type or "")[:MAX_FIELD_LENGTH],
            target_id=str(target_id or "")[:MAX_FIELD_LENGTH],
            metadata=metadata or {},
            prev_hash=prev_hash,
        )
        entry.entry_hash = compute_entry_hash(entry, prev_hash)
        entry.save()

    return entry


def verify_chain() -> ChainBreach | None:
    """Recompute the whole chain and return the first breach, if any."""
    previous_hash = GENESIS_HASH

    for entry in AuditLog.objects.order_by("id").iterator():
        if entry.prev_hash != previous_hash:
            return ChainBreach(entry_id=entry.pk, reason="prev_hash_mismatch")
        if entry.entry_hash != compute_entry_hash(entry, entry.prev_hash):
            return ChainBreach(entry_id=entry.pk, reason="entry_hash_mismatch")
        previous_hash = entry.entry_hash

    return None
