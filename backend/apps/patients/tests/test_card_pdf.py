"""Tests for the printable emergency card PDF (PAT-08)."""

from __future__ import annotations

import pytest
from django.core.cache import cache
from django.urls import reverse

from apps.accounts.models import User
from apps.audit.api import AuditUnavailable
from apps.audit.models import AuditLog
from apps.patients.models import EmergencyCard
from apps.patients.services import (
    add_entry,
    get_or_create_card,
    get_or_create_profile,
)

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
CARD_PDF_URL = "patient-emergency-card-pdf"


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh download counter."""
    cache.clear()


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-card-pdf-patient",
        email="fictitious-card-pdf-patient@example.test",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def auth_client(client, patient: User):
    """Return a client logged in as the patient."""
    client.force_login(patient)
    return client


def test_card_pdf_is_a_pdf_attachment(auth_client) -> None:
    """The response is an uncached PDF attachment."""
    response = auth_client.get(reverse(CARD_PDF_URL))

    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == (
        'attachment; filename="ape-scours-emergency-card.pdf"'
    )
    assert response["Cache-Control"] == "no-store"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response.content.startswith(b"%PDF")


def test_card_pdf_contains_only_the_token_and_creates_the_card(auth_client, patient: User) -> None:
    """The PDF embeds the opaque token, and creates the card once."""
    response = auth_client.get(reverse(CARD_PDF_URL))

    card = EmergencyCard.objects.get(patient__user=patient)
    assert card.token.encode("ascii") in response.content
    assert EmergencyCard.objects.filter(patient__user=patient).count() == 1


def test_card_pdf_excludes_medical_data_and_other_cards(auth_client, patient: User) -> None:
    """Entries, secrets and another patient's token never reach the card."""
    profile = get_or_create_profile(patient)
    add_entry(
        profile,
        "allergy",
        {"substance": "fictitious secret pollen", "severity": "mild"},
        include_in_emergency=True,
    )
    other = User.objects.create_user(
        username="fictitious-card-pdf-other",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    other_card = get_or_create_card(get_or_create_profile(other))

    body = auth_client.get(reverse(CARD_PDF_URL)).content

    assert b"fictitious secret pollen" not in body
    assert b"fictitious-card-pdf-patient@example.test" not in body
    assert other_card.token.encode("ascii") not in body


def test_card_pdf_is_audited(auth_client, patient: User) -> None:
    """The download is journalled with the patient as actor."""
    auth_client.get(reverse(CARD_PDF_URL))

    entry = AuditLog.objects.get(action="patient.card.pdf")
    assert entry.actor_id == patient.pk
    assert entry.actor_role == User.Role.PATIENT
    assert entry.target_type == "emergency_card"


def test_card_pdf_is_refused_when_audit_fails(auth_client, patient: User, monkeypatch) -> None:
    """No token is rendered when the audit write fails."""

    def refuse(*args, **kwargs):
        raise AuditUnavailable()

    monkeypatch.setattr("apps.patients.api.record_access", refuse)

    response = auth_client.get(reverse(CARD_PDF_URL))

    assert response.status_code == 503
    assert not response.content.startswith(b"%PDF")
    assert EmergencyCard.objects.filter(patient__user=patient).count() == 0


def test_card_pdf_is_throttled(auth_client) -> None:
    """Repeated card downloads are rate limited."""
    statuses = [auth_client.get(reverse(CARD_PDF_URL)).status_code for _ in range(11)]

    assert statuses[:10] == [200] * 10
    assert statuses[-1] == 429


def test_regenerated_card_invalidates_the_previous_pdf(auth_client) -> None:
    """A new token replaces the previous one on the next PDF."""
    first = auth_client.get(reverse(CARD_PDF_URL)).content
    previous = auth_client.get(reverse("patient-emergency-card")).json()["token"]

    response = auth_client.post(reverse("patient-emergency-card"))
    assert response.status_code == 200
    new_token = response.json()["token"]
    second = auth_client.get(reverse(CARD_PDF_URL)).content

    assert previous.encode("ascii") in first
    assert new_token.encode("ascii") in second
    assert previous.encode("ascii") not in second


def test_card_pdf_uses_arabic_shape_and_font(auth_client, patient: User) -> None:
    """An Arabic account receives an Arabic-font PDF with the token intact."""
    patient.language = User.Language.ARABIC
    patient.save(update_fields=["language"])

    response = auth_client.get(reverse(CARD_PDF_URL))

    assert response.status_code == 200
    assert b"Amiri" in response.content
    card = EmergencyCard.objects.get(patient__user=patient)
    assert card.token.encode("ascii") in response.content


def test_only_patients_can_download_the_card_pdf(client) -> None:
    """Doctors, administrators and anonymous callers are refused."""
    roles = [
        User.Role.DOCTOR,
        User.Role.HOSPITAL_ADMIN,
        User.Role.SUPER_ADMIN,
    ]
    for index, role in enumerate(roles):
        user = User.objects.create_user(
            username=f"fictitious-card-pdf-role-{index}",
            password=PASSWORD,
            role=role,
        )
        client.force_login(user)
        assert client.get(reverse(CARD_PDF_URL)).status_code == 403

    client.logout()
    assert client.get(reverse(CARD_PDF_URL)).status_code in {401, 403}


def test_card_pdf_labels_are_translated_in_french_and_arabic() -> None:
    """Every emergency card label resolves in both catalogs."""
    from django.utils import translation
    from django.utils.translation import gettext

    with translation.override("fr"):
        assert gettext("APE-scours emergency card") == "Carte d'urgence APE-scours"
        assert gettext("Card identifier") == "Identifiant de la carte"
    with translation.override("ar"):
        assert gettext("APE-scours emergency card") == "بطاقة الطوارئ APE-scours"
        assert gettext("Card identifier") == "معرّف البطاقة"
