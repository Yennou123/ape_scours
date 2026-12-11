"""Tests for the append-only, hash-chained audit log."""

from __future__ import annotations

import pytest
from django.db import IntegrityError, transaction

from apps.accounts.models import User
from apps.audit.models import GENESIS_HASH, AuditLog
from apps.audit.services import compute_entry_hash, record_event, verify_chain

pytestmark = pytest.mark.django_db

GENESIS_HASH_LENGTH = 64


@pytest.fixture
def doctor() -> User:
    """Return a persisted doctor, the actor of the test entries."""
    return User.objects.create_user(
        username="fictitious-doctor",
        password="fictitious-password-for-tests",
        role=User.Role.DOCTOR,
    )


def test_first_entry_starts_from_genesis(doctor: User) -> None:
    """The first entry points to the genesis hash and is hashed correctly."""
    entry = record_event(doctor, "share.created", target_type="patient", target_id="42")

    assert entry.prev_hash == GENESIS_HASH
    assert len(entry.entry_hash) == GENESIS_HASH_LENGTH
    assert entry.entry_hash == compute_entry_hash(entry, GENESIS_HASH)
    assert verify_chain() is None


def test_entries_are_chained(doctor: User) -> None:
    """Each entry links to the previous one and the chain verifies."""
    first = record_event(doctor, "share.created", target_type="patient", target_id="42")
    second = record_event(doctor, "share.revoked", target_type="patient", target_id="42")

    assert second.prev_hash == first.entry_hash
    assert second.entry_hash != first.entry_hash
    assert verify_chain() is None


def test_entry_stores_actor_snapshot(doctor: User) -> None:
    """The actor is stored as an immutable snapshot."""
    entry = record_event(doctor, "access.granted")

    assert entry.actor_id == doctor.pk
    assert entry.actor_role == User.Role.DOCTOR
    assert entry.metadata == {}


def test_update_is_refused(doctor: User) -> None:
    """Saving an existing entry is refused."""
    entry = record_event(doctor, "share.created")
    entry.action = "tampered"

    with pytest.raises(ValueError, match="append-only"):
        entry.save()

    assert AuditLog.objects.get(pk=entry.pk).action == "share.created"


def test_delete_is_refused(doctor: User) -> None:
    """Deleting an entry is refused."""
    entry = record_event(doctor, "share.created")

    with pytest.raises(ValueError, match="append-only"):
        entry.delete()

    assert AuditLog.objects.filter(pk=entry.pk).exists()


def test_tampering_is_detected(doctor: User) -> None:
    """A direct database alteration breaks verification on that entry."""
    first = record_event(doctor, "share.created")
    second = record_event(doctor, "share.revoked")

    AuditLog.objects.filter(pk=second.pk).update(action="tampered")

    breach = verify_chain()
    assert breach is not None
    assert breach.entry_id == second.pk
    assert breach.reason == "entry_hash_mismatch"
    assert first.entry_hash == AuditLog.objects.get(pk=first.pk).entry_hash


def test_chain_fork_is_refused(doctor: User) -> None:
    """Two entries cannot share the same predecessor hash."""
    first = record_event(doctor, "share.created")

    with pytest.raises(IntegrityError), transaction.atomic():
        AuditLog.objects.create(
            created_at=first.created_at,
            actor_id=doctor.pk,
            actor_role=User.Role.DOCTOR,
            action="forged.entry",
            prev_hash=first.prev_hash,
            entry_hash="f" * GENESIS_HASH_LENGTH,
        )


def test_record_event_requires_persisted_actor() -> None:
    """An entry can never be written without a persisted actor."""
    with pytest.raises(ValueError, match="persisted actor"):
        record_event(None, "share.created")

    with pytest.raises(ValueError, match="persisted actor"):
        record_event(User(username="not-saved"), "share.created")


def test_record_event_requires_action(doctor: User) -> None:
    """An entry can never be written without an action."""
    with pytest.raises(ValueError, match="non-empty action"):
        record_event(doctor, "   ")


def test_nothing_is_written_when_validation_fails(doctor: User) -> None:
    """A refused write leaves the log untouched."""
    with pytest.raises(ValueError):
        record_event(None, "share.created")

    assert AuditLog.objects.count() == 0
