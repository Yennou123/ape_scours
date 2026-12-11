"""Tests for the patient entry endpoints."""

from __future__ import annotations

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.audit.services import verify_chain
from apps.patients.api import (
    ACTION_CREATE,
    ACTION_DELETE,
    ACTION_DENIED,
    ACTION_LIST,
    ACTION_READ,
    ACTION_UPDATE,
)
from apps.patients.models import MedicalEntry
from apps.patients.services import add_entry, get_or_create_profile

pytestmark = pytest.mark.django_db

ALLERGY = {"substance": "fictitious-peanut", "severity": "moderate"}
CONDITION = {"name": "fictitious-condition"}
PASSWORDS = "fictitious-password-for-tests"


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-patient", password=PASSWORDS, role=User.Role.PATIENT
    )


@pytest.fixture
def other_patient() -> User:
    """Return another persisted patient."""
    return User.objects.create_user(
        username="fictitious-other", password=PASSWORDS, role=User.Role.PATIENT
    )


@pytest.fixture
def auth_client(client, patient: User):
    """Return a client logged in as the patient."""
    client.force_login(patient)
    return client


def test_list_returns_only_own_entries(auth_client, patient: User, other_patient: User) -> None:
    """A patient only ever sees their own entries."""
    own_profile = get_or_create_profile(patient)
    other_profile = get_or_create_profile(other_patient)
    add_entry(own_profile, MedicalEntry.EntryType.ALLERGY, ALLERGY)
    add_entry(other_profile, MedicalEntry.EntryType.CONDITION, CONDITION)

    response = auth_client.get(reverse("patient-entries"))

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["payload"] == ALLERGY


def test_create_encrypts_the_payload(auth_client, patient: User) -> None:
    """Creating an entry returns the plaintext payload and stores it encrypted."""
    response = auth_client.post(
        reverse("patient-entries"),
        data={
            "entry_type": MedicalEntry.EntryType.ALLERGY,
            "payload": ALLERGY,
            "include_in_emergency": True,
        },
        content_type="application/json",
    )

    assert response.status_code == 201
    body = response.json()
    assert body["payload"] == ALLERGY
    assert body["include_in_emergency"] is True
    assert "v1:" not in response.content.decode()

    stored = MedicalEntry.objects.get(uid=body["uid"])
    assert stored.payload.startswith("v1:")
    assert "peanut" not in stored.payload
    assert stored.patient.user_id == patient.pk


def test_create_refuses_a_non_object_payload(auth_client) -> None:
    """A payload that is not a JSON object is rejected."""
    response = auth_client.post(
        reverse("patient-entries"),
        data={"entry_type": MedicalEntry.EntryType.ALLERGY, "payload": ["fictitious"]},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert "payload" in response.json()
    assert MedicalEntry.objects.count() == 0


def test_create_refuses_an_unknown_entry_type(auth_client) -> None:
    """An undeclared entry type is rejected with a generic validation error."""
    response = auth_client.post(
        reverse("patient-entries"),
        data={"entry_type": "intruder", "payload": ALLERGY},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert "entry_type" in response.json()


def test_detail_of_another_patient_is_not_found(auth_client, other_patient: User) -> None:
    """Another patient's entry is not reachable, even with its identifier."""
    other_profile = get_or_create_profile(other_patient)
    entry = add_entry(other_profile, MedicalEntry.EntryType.ALLERGY, ALLERGY)

    response = auth_client.get(reverse("patient-entry-detail", kwargs={"uid": entry.uid}))

    assert response.status_code == 404


def test_patch_reencrypts_the_payload(auth_client, patient: User) -> None:
    """Patching the payload stores a new ciphertext."""
    entry = add_entry(get_or_create_profile(patient), MedicalEntry.EntryType.ALLERGY, ALLERGY)
    previous = entry.payload

    response = auth_client.patch(
        reverse("patient-entry-detail", kwargs={"uid": entry.uid}),
        data={"payload": {"substance": "fictitious-other"}},
        content_type="application/json",
    )

    assert response.status_code == 200
    assert response.json()["payload"] == {"substance": "fictitious-other"}

    entry.refresh_from_db()
    assert entry.payload != previous
    assert "fictitious-other" not in entry.payload


def test_patch_of_another_patient_is_not_found(auth_client, other_patient: User) -> None:
    """A patient cannot modify another patient's entry."""
    entry = add_entry(get_or_create_profile(other_patient), MedicalEntry.EntryType.ALLERGY, ALLERGY)

    response = auth_client.patch(
        reverse("patient-entry-detail", kwargs={"uid": entry.uid}),
        data={"include_in_emergency": True},
        content_type="application/json",
    )

    assert response.status_code == 404
    entry.refresh_from_db()
    assert entry.include_in_emergency is False


def test_delete_removes_the_entry(auth_client, patient: User) -> None:
    """A patient can delete their own entry."""
    entry = add_entry(
        get_or_create_profile(patient), MedicalEntry.EntryType.HISTORY, {"note": "fictitious"}
    )

    response = auth_client.delete(reverse("patient-entry-detail", kwargs={"uid": entry.uid}))

    assert response.status_code == 204
    assert MedicalEntry.objects.filter(pk=entry.pk).exists() is False


@pytest.mark.parametrize(
    "role", [User.Role.DOCTOR, User.Role.HOSPITAL_ADMIN, User.Role.SUPER_ADMIN]
)
def test_other_roles_are_refused(client, role: str) -> None:
    """Doctors and administrators cannot reach the patient endpoints."""
    user = User.objects.create_user(username=f"fictitious-{role}", password=PASSWORDS, role=role)
    client.force_login(user)

    response = client.get(reverse("patient-entries"))

    assert response.status_code == 403


def test_anonymous_is_refused(client) -> None:
    """An unauthenticated request is refused."""
    response = client.get(reverse("patient-entries"))

    assert response.status_code in {401, 403}


def test_list_is_journalised(auth_client, patient: User) -> None:
    """Reading the list writes one audit entry for the caller."""
    auth_client.get(reverse("patient-entries"))

    log = AuditLog.objects.get()
    assert log.action == ACTION_LIST
    assert log.actor_id == patient.pk
    assert log.actor_role == User.Role.PATIENT
    assert log.target_type == "medical_entry"


def test_create_is_journalised(auth_client) -> None:
    """Creating an entry is journalised."""
    auth_client.post(
        reverse("patient-entries"),
        data={"entry_type": MedicalEntry.EntryType.ALLERGY, "payload": ALLERGY},
        content_type="application/json",
    )

    assert AuditLog.objects.get().action == ACTION_CREATE


def test_read_update_delete_are_journalised(auth_client, patient: User) -> None:
    """Each detail operation leaves its own trace, linked to the entry."""
    entry = add_entry(get_or_create_profile(patient), MedicalEntry.EntryType.ALLERGY, ALLERGY)
    detail = reverse("patient-entry-detail", kwargs={"uid": entry.uid})

    auth_client.get(detail)
    auth_client.patch(detail, data={"include_in_emergency": True}, content_type="application/json")
    auth_client.delete(detail)

    logs = list(AuditLog.objects.order_by("id"))
    assert [log.action for log in logs] == [ACTION_READ, ACTION_UPDATE, ACTION_DELETE]
    assert {log.target_id for log in logs} == {str(entry.uid)}


def test_denied_access_is_journalised(auth_client, other_patient: User) -> None:
    """Probing another patient's entry is refused and journalised."""
    entry = add_entry(get_or_create_profile(other_patient), MedicalEntry.EntryType.ALLERGY, ALLERGY)

    response = auth_client.get(reverse("patient-entry-detail", kwargs={"uid": entry.uid}))

    assert response.status_code == 404
    log = AuditLog.objects.get()
    assert log.action == ACTION_DENIED
    assert log.target_id == str(entry.uid)


def test_audit_failure_refuses_reads(auth_client, patient: User, monkeypatch) -> None:
    """When the audit write fails, no medical data is returned."""
    add_entry(get_or_create_profile(patient), MedicalEntry.EntryType.ALLERGY, ALLERGY)
    monkeypatch.setattr("apps.audit.api.record_event", explode)

    response = auth_client.get(reverse("patient-entries"))

    assert response.status_code == 503
    assert "payload" not in response.content.decode()
    assert AuditLog.objects.count() == 0


def test_audit_failure_prevents_writes(auth_client, monkeypatch) -> None:
    """When the audit write fails, nothing is created."""
    monkeypatch.setattr("apps.audit.api.record_event", explode)

    response = auth_client.post(
        reverse("patient-entries"),
        data={"entry_type": MedicalEntry.EntryType.ALLERGY, "payload": ALLERGY},
        content_type="application/json",
    )

    assert response.status_code == 503
    assert MedicalEntry.objects.count() == 0


def test_chain_remains_valid_after_operations(auth_client, patient: User) -> None:
    """A normal session leaves an unbroken chain."""
    entry = add_entry(get_or_create_profile(patient), MedicalEntry.EntryType.ALLERGY, ALLERGY)
    detail = reverse("patient-entry-detail", kwargs={"uid": entry.uid})

    auth_client.get(reverse("patient-entries"))
    auth_client.get(detail)
    auth_client.patch(detail, data={"include_in_emergency": True}, content_type="application/json")

    assert AuditLog.objects.count() == 3
    assert verify_chain() is None


def explode(*args, **kwargs) -> None:
    """Stand-in for a failing audit write."""
    raise RuntimeError("audit store unavailable")
