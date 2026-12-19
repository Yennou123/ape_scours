"""Tests for patient account deletion requests (PAT-05)."""

from __future__ import annotations

import pytest
from django.core.cache import cache
from django.urls import reverse

from apps.accounts.deletion import (
    MAX_REASON_LENGTH,
    file_deletion_request,
    latest_deletion_request,
    pending_deletion_request,
)
from apps.accounts.models import AccountDeletionRequest, User
from apps.audit.api import AuditUnavailable
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
DELETION_URL = "account-deletion"


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh filing counter."""
    cache.clear()


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-deletion-patient",
        email="fictitious-deletion@example.test",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def other_patient() -> User:
    """Return a second patient."""
    return User.objects.create_user(
        username="fictitious-deletion-other",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def auth_client(client, patient: User):
    """Return a client logged in as the patient."""
    client.force_login(patient)
    return client


def test_filing_creates_one_pending_request(auth_client, patient: User) -> None:
    """The patient files a request; nothing is deleted and it is audited."""
    response = auth_client.post(
        reverse(DELETION_URL),
        {"reason": "  fictitious change of provider  "},
        content_type="application/json",
    )

    assert response.status_code == 201
    body = response.json()["request"]
    assert body["status"] == AccountDeletionRequest.Status.PENDING
    assert body["reason"] == "fictitious change of provider"
    assert body["reference"]
    assert body["decided_at"] is None
    assert body["completed_at"] is None
    assert "decision_note" not in body
    assert "decided_by" not in body

    row = AccountDeletionRequest.objects.get()
    assert row.user_id == patient.pk
    assert row.reference == body["reference"]
    assert User.objects.filter(pk=patient.pk).exists()
    entry = AuditLog.objects.get(action="patient.deletion_requested")
    assert entry.actor_id == patient.pk
    assert entry.target_type == "account_deletion_request"
    assert entry.target_id == str(row.pk)


def test_a_second_filing_reuses_the_pending_request(auth_client, patient: User) -> None:
    """Only one pending request exists and the audit is written once."""
    first = auth_client.post(reverse(DELETION_URL), {}, content_type="application/json")
    second = auth_client.post(reverse(DELETION_URL), {}, content_type="application/json")

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["request"]["id"] == first.json()["request"]["id"]
    assert second.json()["request"]["reference"] == first.json()["request"]["reference"]
    assert AccountDeletionRequest.objects.filter(user=patient).count() == 1
    assert AuditLog.objects.filter(action="patient.deletion_requested").count() == 1


def test_a_new_filing_is_possible_after_a_decision(auth_client, patient: User) -> None:
    """A rejected request does not block a later one."""
    first = auth_client.post(reverse(DELETION_URL), {}, content_type="application/json")
    AccountDeletionRequest.objects.filter(pk=first.json()["request"]["id"]).update(
        status=AccountDeletionRequest.Status.REJECTED
    )

    second = auth_client.post(reverse(DELETION_URL), {}, content_type="application/json")

    assert second.status_code == 201
    assert AccountDeletionRequest.objects.filter(user=patient).count() == 2


def test_reason_is_optional_and_bounded(auth_client) -> None:
    """An empty reason is accepted, an oversized one is refused."""
    empty = auth_client.post(reverse(DELETION_URL), {}, content_type="application/json")
    assert empty.status_code == 201
    assert empty.json()["request"]["reason"] == ""

    too_long = auth_client.post(
        reverse(DELETION_URL),
        {"reason": "x" * (MAX_REASON_LENGTH + 1)},
        content_type="application/json",
    )
    assert too_long.status_code == 400
    assert "reason" in too_long.json()


def test_reading_the_status_before_any_request(auth_client) -> None:
    """The status endpoint returns null before the first filing."""
    response = auth_client.get(reverse(DELETION_URL))

    assert response.status_code == 200
    assert response.json() == {"request": None}
    assert AuditLog.objects.filter(action="patient.deletion_request.read").exists()


def test_reading_returns_the_latest_request(auth_client, patient: User) -> None:
    """The patient sees their own latest request."""
    created = auth_client.post(
        reverse(DELETION_URL),
        {"reason": "fictitious reason"},
        content_type="application/json",
    ).json()["request"]

    response = auth_client.get(reverse(DELETION_URL))

    assert response.status_code == 200
    assert response.json()["request"] == created


def test_another_patient_sees_nothing(auth_client, other_patient: User) -> None:
    """A request is only visible to its own author."""
    auth_client.post(reverse(DELETION_URL), {}, content_type="application/json")

    auth_client.force_login(other_patient)
    response = auth_client.get(reverse(DELETION_URL))

    assert response.status_code == 200
    assert response.json() == {"request": None}


def test_filing_is_refused_when_audit_fails(auth_client, patient, monkeypatch) -> None:
    """No request is stored when it cannot be journalled."""

    def refuse(*args, **kwargs):
        raise AuditUnavailable()

    monkeypatch.setattr("apps.accounts.deletion.record_access", refuse)

    response = auth_client.post(reverse(DELETION_URL), {}, content_type="application/json")

    assert response.status_code == 503
    assert not AccountDeletionRequest.objects.filter(user=patient).exists()


def test_filing_is_throttled_but_status_is_not(auth_client) -> None:
    """Mass filings are rate limited; reading the status stays available."""
    statuses = [
        auth_client.post(reverse(DELETION_URL), {}, content_type="application/json").status_code
        for _ in range(6)
    ]

    assert statuses[0] == 201
    assert statuses[1:-1] == [200] * 4
    assert statuses[-1] == 429
    for _ in range(10):
        assert auth_client.get(reverse(DELETION_URL)).status_code == 200


def test_only_patients_may_file_or_read(client) -> None:
    """Doctors, administrators and anonymous callers are refused."""
    roles = [
        User.Role.DOCTOR,
        User.Role.HOSPITAL_ADMIN,
        User.Role.SUPER_ADMIN,
    ]
    for index, role in enumerate(roles):
        user = User.objects.create_user(
            username=f"fictitious-deletion-role-{index}",
            password=PASSWORD,
            role=role,
        )
        client.force_login(user)
        assert client.get(reverse(DELETION_URL)).status_code == 403
        assert (
            client.post(
                reverse(DELETION_URL),
                {},
                content_type="application/json",
            ).status_code
            == 403
        )

    client.logout()
    assert client.get(reverse(DELETION_URL)).status_code in {401, 403}
    assert client.post(
        reverse(DELETION_URL),
        {},
        content_type="application/json",
    ).status_code in {401, 403}


def test_service_helpers_report_pending_and_latest(patient: User) -> None:
    """The service returns the pending row and the latest row."""
    assert pending_deletion_request(patient) is None
    assert latest_deletion_request(patient) is None

    row, created = file_deletion_request(patient, "fictitious reason")
    duplicate, created_again = file_deletion_request(patient, "other reason")

    assert created is True
    assert created_again is False
    assert duplicate.pk == row.pk
    assert duplicate.reason == "fictitious reason"
    assert pending_deletion_request(patient).pk == row.pk
    assert latest_deletion_request(patient).pk == row.pk
