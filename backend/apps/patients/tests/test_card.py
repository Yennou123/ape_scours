"""Tests for the emergency card."""

from __future__ import annotations

import pytest

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.patients.models import EmergencyCard
from apps.patients.services import (
    get_or_create_card,
    get_or_create_profile,
    regenerate_card,
)

pytestmark = pytest.mark.django_db

PASSWORD = "fictitious-password-for-tests"


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-card-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def profile(patient: User):
    """Return the patient profile."""
    return get_or_create_profile(patient)


def test_card_is_created_once_with_an_opaque_token(profile) -> None:
    """The card exists once per patient and holds a long random token."""
    card = get_or_create_card(profile)
    same = get_or_create_card(profile)

    assert same.pk == card.pk
    assert same.token == card.token
    assert len(card.token) >= 40
    assert str(card.patient_id) not in card.token
    assert " " not in card.token


def test_cards_are_unique_per_patient(profile, patient: User) -> None:
    """Two patients never share a card token."""
    other = User.objects.create_user(
        username="fictitious-other-card-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    other_profile = get_or_create_profile(other)

    first = get_or_create_card(profile)
    second = get_or_create_card(other_profile)

    assert first.token != second.token


def test_regenerating_invalidates_the_previous_token(profile) -> None:
    """An old printed card no longer resolves after regeneration."""
    card = get_or_create_card(profile)
    previous = card.token

    regenerated = regenerate_card(profile)

    assert regenerated.pk == card.pk
    assert regenerated.token != previous
    assert EmergencyCard.objects.filter(token=previous).exists() is False
    assert EmergencyCard.objects.filter(token=regenerated.token).exists() is True


def test_regeneration_is_journalised(profile, patient: User) -> None:
    """Regenerating the card leaves a trace."""
    get_or_create_card(profile)

    regenerate_card(profile)

    log = AuditLog.objects.get()
    assert log.action == "emergency_card.regenerated"
    assert log.actor_id == patient.pk
    assert log.actor_role == User.Role.PATIENT


def test_failed_audit_rolls_back_regeneration(profile, monkeypatch) -> None:
    """A card whose regeneration cannot be journalised keeps its token."""
    card = get_or_create_card(profile)
    previous = card.token
    monkeypatch.setattr("apps.patients.services.record_event", explode)

    with pytest.raises(RuntimeError):
        regenerate_card(profile)

    card.refresh_from_db()
    assert card.token == previous


def test_card_disappears_with_the_profile(profile) -> None:
    """Deleting the patient profile removes the card."""
    get_or_create_card(profile)

    profile.delete()

    assert EmergencyCard.objects.count() == 0


def explode(*args, **kwargs) -> None:
    """Stand-in for a failing audit write."""
    raise RuntimeError("audit store unavailable")
