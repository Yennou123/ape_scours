"""Tests for the patient emergency card endpoints."""

from __future__ import annotations

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.patients.models import EmergencyCard

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-card-api-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def auth_client(client, patient: User):
    """Return a client logged in as the patient."""
    client.force_login(patient)
    return client


def test_get_card_creates_it_once(auth_client, patient: User) -> None:
    """The first read creates the card, the second reuses it."""
    first = auth_client.get(reverse("patient-emergency-card"))
    second = auth_client.get(reverse("patient-emergency-card"))

    assert first.status_code == 200
    assert first.json()["token"] == second.json()["token"]
    assert EmergencyCard.objects.filter(patient__user=patient).count() == 1
    assert AuditLog.objects.filter(action="patient.card.read").count() == 2


def test_post_regenerates_the_token(auth_client, patient: User) -> None:
    """Regeneration invalidates the previously printed token."""
    previous = auth_client.get(reverse("patient-emergency-card")).json()["token"]

    response = auth_client.post(reverse("patient-emergency-card"))

    assert response.status_code == 200
    assert response.json()["token"] != previous
    assert EmergencyCard.objects.filter(token=previous).exists() is False
    assert AuditLog.objects.filter(action="emergency_card.regenerated").exists()


def test_get_is_journalised_before_the_token(auth_client, patient: User) -> None:
    """A read is traced, with the patient as actor."""
    auth_client.get(reverse("patient-emergency-card"))

    log = AuditLog.objects.get()
    assert log.action == "patient.card.read"
    assert log.actor_id == patient.pk
    assert log.actor_role == User.Role.PATIENT


@pytest.mark.parametrize(
    "role",
    [User.Role.DOCTOR, User.Role.HOSPITAL_ADMIN, User.Role.SUPER_ADMIN],
)
def test_other_roles_are_refused(client, role: str) -> None:
    """Doctors and administrators have no access to the patient card route."""
    user = User.objects.create_user(
        username=f"fictitious-card-{role}",
        password=PASSWORD,
        role=role,
    )
    client.force_login(user)

    assert client.get(reverse("patient-emergency-card")).status_code == 403
    assert client.post(reverse("patient-emergency-card")).status_code == 403


def test_anonymous_is_refused(client) -> None:
    """An unauthenticated request is refused."""
    response = client.get(reverse("patient-emergency-card"))

    assert response.status_code in {401, 403}
