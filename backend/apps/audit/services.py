"""Write and verify the append-only, hash-chained audit log.

On PostgreSQL, migration ``audit.0002`` installs a trigger that refuses every
``UPDATE`` and ``DELETE`` on the audit table, so bulk queryset writes and raw
SQL cannot alter existing entries. The SQLite development fallback relies on
the model guards only.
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

#: Session-independent lock key serialising every append on PostgreSQL.
CHAIN_LOCK_ID = 0x4150455F41554449  # "APE_AUDI"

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


def _lock_chain() -> None:
    """Serialise appenders for the current transaction.

    A row lock cannot protect the first insertion (there is no row yet), so
    PostgreSQL appends take a transaction-scoped advisory lock. On other
    backends (SQLite in development) the database itself is single-writer.
    """
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [CHAIN_LOCK_ID])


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
        _lock_chain()
        last = AuditLog.objects.order_by("-id").first()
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
