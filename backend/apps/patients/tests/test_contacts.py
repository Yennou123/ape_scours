"""Tests for structured emergency contacts (encrypted entries)."""

from __future__ import annotations

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.patients.contacts import (
    EmergencyContactError,
    emergency_contact_from_payload,
    normalize_emergency_contact,
)
from apps.patients.models import MedicalEntry
from apps.patients.services import (
    add_entry,
    get_or_create_profile,
    read_entry,
    update_entry,
)

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
CONTACT = {
    "name": "Fictitious Contact",
    "phone": "0612345678",
    "relationship": "neighbour",
    "notify_sms": True,
}


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-contact-patient",
        email="fictitious-contact-patient@example.test",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def auth_client(client, patient: User):
    """Return a client logged in as the patient."""
    client.force_login(patient)
    return client


def test_contact_is_normalised_to_an_e164_number() -> None:
    """The stored shape is fixed and the phone number is canonical."""
    contact = normalize_emergency_contact(
        {**CONTACT, "extra": "dropped", "name": "  Fictitious   Contact "}
    )

    assert contact == {
        "name": "Fictitious Contact",
        "phone": "+212612345678",
        "relationship": "neighbour",
        "notify_sms": True,
    }


def test_contact_defaults_are_safe() -> None:
    """A missing relationship is empty and SMS notifications stay off."""
    contact = normalize_emergency_contact({"name": "Fictitious Contact", "phone": "+212612345678"})

    assert contact["relationship"] == ""
    assert contact["notify_sms"] is False


@pytest.mark.parametrize(
    "payload",
    [
        None,
        "not-an-object",
        [],
        {"phone": "+212612345678"},
        {"name": "Fictitious Contact"},
        {"name": "   ", "phone": "+212612345678"},
        {"name": "x" * 200, "phone": "+212612345678"},
        {"name": "Fictitious Contact", "phone": "not-a-phone"},
        {"name": "Fictitious Contact", "phone": "+212612345678", "notify_sms": "yes"},
        {
            "name": "Fictitious Contact",
            "phone": "+212612345678",
            "relationship": "r" * 200,
        },
    ],
)
def test_invalid_contacts_are_refused(payload) -> None:
    """Malformed contacts never reach the encrypted store."""
    with pytest.raises(EmergencyContactError):
        normalize_emergency_contact(payload)


def test_legacy_contact_is_ignored_not_rejected() -> None:
    """A free-form contact stored before the schema stays readable as legacy."""
    assert emergency_contact_from_payload({"note": "fictitious legacy"}) is None
    assert emergency_contact_from_payload(CONTACT) is not None


def test_entry_is_stored_encrypted_with_the_structured_shape(patient: User) -> None:
    """The service normalises before encrypting and never stores the plaintext."""
    profile = get_or_create_profile(patient)

    entry = add_entry(
        profile,
        MedicalEntry.EntryType.EMERGENCY_CONTACT,
        CONTACT,
        include_in_emergency=True,
    )

    assert entry.include_in_emergency is True
    assert "612345678" not in entry.payload
    assert read_entry(entry) == {
        "name": "Fictitious Contact",
        "phone": "+212612345678",
        "relationship": "neighbour",
        "notify_sms": True,
    }


def test_update_entry_normalises_a_contact(patient: User) -> None:
    """An update re-encrypts the normalised contact."""
    profile = get_or_create_profile(patient)
    entry = add_entry(profile, MedicalEntry.EntryType.EMERGENCY_CONTACT, CONTACT)

    update_entry(entry, {**CONTACT, "notify_sms": False, "name": "Fictitious Updated"})

    assert read_entry(entry)["name"] == "Fictitious Updated"
    assert read_entry(entry)["notify_sms"] is False


def test_api_creates_a_structured_contact(auth_client) -> None:
    """The endpoint accepts a valid structured contact."""
    response = auth_client.post(
        reverse("patient-entries"),
        data={
            "entry_type": MedicalEntry.EntryType.EMERGENCY_CONTACT,
            "payload": CONTACT,
            "include_in_emergency": True,
        },
        content_type="application/json",
    )

    assert response.status_code == 201
    assert response.json()["payload"]["phone"] == "+212612345678"


def test_api_refuses_an_invalid_contact_without_detail(auth_client) -> None:
    """An invalid contact gets a generic field error, not a parser message."""
    response = auth_client.post(
        reverse("patient-entries"),
        data={
            "entry_type": MedicalEntry.EntryType.EMERGENCY_CONTACT,
            "payload": {"name": "Fictitious Contact", "phone": "not-a-phone"},
        },
        content_type="application/json",
    )

    assert response.status_code == 400
    assert response.json() == {"payload": ["Le contact d'urgence est invalide."]}


def test_api_refuses_a_contact_typed_patch_without_payload(auth_client, patient: User) -> None:
    """Switching an entry to a contact requires a structured payload."""
    profile = get_or_create_profile(patient)
    entry = add_entry(profile, MedicalEntry.EntryType.HISTORY, {"note": "fictitious"})

    response = auth_client.patch(
        reverse("patient-entry-detail", kwargs={"uid": entry.uid}),
        data={"entry_type": MedicalEntry.EntryType.EMERGENCY_CONTACT},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert "payload" in response.json()


def test_api_refuses_an_invalid_contact_patch(auth_client, patient: User) -> None:
    """A malformed payload on update is refused before encryption."""
    profile = get_or_create_profile(patient)
    entry = add_entry(profile, MedicalEntry.EntryType.EMERGENCY_CONTACT, CONTACT)

    response = auth_client.patch(
        reverse("patient-entry-detail", kwargs={"uid": entry.uid}),
        data={"payload": {"name": "Fictitious Contact"}},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert response.json() == {"payload": ["Le contact d'urgence est invalide."]}
