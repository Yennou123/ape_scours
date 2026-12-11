"""Tests for the patient access journal."""

from __future__ import annotations

import pytest
from apps.access.models import EmergencyAccess, ShareGrant
from apps.access.services import (
    create_emergency_access,
    create_share_grant,
    redeem_share_grant,
)
from apps.accounts.models import User
from apps.hospitals.models import DoctorProfile
from apps.patients.models import MedicalEntry
from apps.patients.services import add_entry, get_or_create_profile
from django.urls import reverse

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-journal-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def profile(patient: User):
    """Return the patient profile."""
    return get_or_create_profile(patient)


@pytest.fixture
def other_patient() -> User:
    """Return another persisted patient."""
    return User.objects.create_user(
        username="fictitious-other-journal-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def auth_client(client, patient: User):
    """Return a client logged in as the patient."""
    client.force_login(patient)
    return client


def journal_actions(auth_client) -> list[str]:
    """Return the action codes of the first journal page."""
    response = auth_client.get(reverse("patient-journal"))

    assert response.status_code == 200
    return [entry["action"] for entry in response.json()["results"]]


def test_journal_lists_own_events(patient: User, profile, auth_client) -> None:
    """The patient sees the events they triggered."""
    create_share_grant(profile, scope=ShareGrant.Scope.READ)

    response = auth_client.get(reverse("patient-journal"))

    assert response.status_code == 200
    body = response.json()
    assert body["count"] >= 1
    actions = [entry["action"] for entry in body["results"]]
    assert "share.created" in actions
    assert "patient.journal.read" in actions
    assert set(body["results"][0]) >= {
        "created_at",
        "action",
        "actor_role",
        "target_type",
        "target_id",
        "category",
    }


def test_journal_never_shows_another_patient(
    patient: User, other_patient: User, auth_client
) -> None:
    """Another patient's activity stays invisible."""
    other_profile = get_or_create_profile(other_patient)
    create_share_grant(other_profile, scope=ShareGrant.Scope.READ)

    actions = journal_actions(auth_client)

    assert actions == ["patient.journal.read"]


def test_journal_shows_doctor_access(patient: User, profile, doctor: DoctorProfile, client) -> None:
    """A shared consultation and a break-glass read appear in the journal."""
    grant, raw_code = create_share_grant(profile, scope=ShareGrant.Scope.READ)
    redeem_share_grant(raw_code, doctor)
    add_entry(
        profile,
        MedicalEntry.EntryType.ALLERGY,
        {"substance": "fictitious-peanut"},
        include_in_emergency=True,
    )
    create_emergency_access(
        doctor,
        profile,
        reason=EmergencyAccess.Reason.UNCONSCIOUS,
    )

    client.force_login(doctor.user)
    assert (
        client.get(reverse("doctor-patient-entries", kwargs={"patient_id": profile.pk})).status_code
        == 200
    )

    client.force_login(patient)
    response = client.get(reverse("patient-journal"))
    actions = [entry["action"] for entry in response.json()["results"]]

    assert "share.redeemed" in actions
    assert "doctor.emergency.read" in actions
    assert "emergency.started" in actions
    assert grant.check_code(raw_code) is True


def test_categories_are_grouped(auth_client, profile, doctor: DoctorProfile) -> None:
    """Events are grouped for the interface."""
    create_share_grant(profile, scope=ShareGrant.Scope.READ)
    create_emergency_access(
        doctor,
        profile,
        reason=EmergencyAccess.Reason.UNCONSCIOUS,
    )

    response = auth_client.get(reverse("patient-journal"))
    by_action = {entry["action"]: entry["category"] for entry in response.json()["results"]}

    assert by_action["share.created"] == "share"
    assert by_action["emergency.started"] == "emergency"
    assert by_action["patient.journal.read"] == "account"


def test_journal_is_paginated(auth_client, profile) -> None:
    """The journal is paginated with a bounded page size."""
    for _ in range(12):
        create_share_grant(profile, scope=ShareGrant.Scope.READ)

    first = auth_client.get(reverse("patient-journal"), {"page_size": 5})
    second = auth_client.get(reverse("patient-journal"), {"page_size": 5, "page": 2})

    assert first.status_code == 200
    assert len(first.json()["results"]) == 5
    assert first.json()["count"] == 13
    assert first.json()["next"] is not None
    assert second.json()["previous"] is not None


def test_journal_contains_no_medical_payload(auth_client, profile) -> None:
    """Audit rows never carry the decrypted content."""
    add_entry(
        profile,
        MedicalEntry.EntryType.ALLERGY,
        {"substance": "fictitious-peanut"},
    )

    response = auth_client.get(reverse("patient-journal"))

    assert response.status_code == 200
    assert "fictitious-peanut" not in response.content.decode()


@pytest.mark.parametrize(
    "role",
    [User.Role.DOCTOR, User.Role.HOSPITAL_ADMIN, User.Role.SUPER_ADMIN],
)
def test_other_roles_are_refused(client, role: str) -> None:
    """Only the patient reads their own journal."""
    user = User.objects.create_user(
        username=f"fictitious-journal-{role}",
        password=PASSWORD,
        role=role,
    )
    client.force_login(user)

    assert client.get(reverse("patient-journal")).status_code == 403


def test_anonymous_is_refused(client) -> None:
    """An unauthenticated request is refused."""
    response = client.get(reverse("patient-journal"))

    assert response.status_code in {401, 403}
