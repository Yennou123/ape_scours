"""Concurrency test for the audit chain (PostgreSQL only)."""

from __future__ import annotations

import threading

import pytest
from django.db import connection

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.audit.services import record_event, verify_chain

THREADS = 2

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(
        connection.vendor != "postgresql",
        reason="Appends are serialised with pg_advisory_xact_lock (PostgreSQL).",
    ),
]


@pytest.fixture
def doctor() -> User:
    """Return a persisted doctor shared by the concurrent writers."""
    return User.objects.create_user(
        username="fictitious-concurrent-doctor",
        password="fictitious-password-for-tests",
        role=User.Role.DOCTOR,
    )


def test_concurrent_appends_keep_the_chain_intact(doctor: User) -> None:
    """Two simultaneous writes produce a single, unbroken chain."""
    barrier = threading.Barrier(THREADS)
    errors: list[BaseException] = []

    def append(index: int) -> None:
        try:
            barrier.wait(timeout=10)
            actor = User.objects.get(pk=doctor.pk)
            record_event(actor, f"concurrent.append.{index}")
        except BaseException as exc:  # noqa: BLE001 - reported through the assertion
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=append, args=(index,)) for index in range(THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == []
    assert AuditLog.objects.count() == THREADS
    assert verify_chain() is None
