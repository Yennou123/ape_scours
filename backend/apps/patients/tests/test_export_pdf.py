"""Tests for the printable patient record export (PAT-05)."""

from __future__ import annotations

import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.access.models import EmergencyAccess
from apps.access.services import create_emergency_access, create_share_grant
from apps.accounts.models import User
from apps.accounts.services import generate_recovery_codes
from apps.audit.api import AuditUnavailable
from apps.audit.models import AuditLog
from apps.documents.services import store_document
from apps.hospitals.models import DoctorProfile, Hospital
from apps.patients.models import PatientProfile
from apps.patients.services import (
    add_entry,
    get_or_create_card,
    get_or_create_profile,
    set_secret_code,
)

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
EMAIL = "fictitious-pdf-patient@example.test"
PDF = b"%PDF-1.7 fictitious medical document"
EXPORT_URL = "patient-export-pdf"


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh export counter."""
    cache.clear()


@pytest.fixture
def patient() -> User:
    """Return a persisted patient with an address."""
    return User.objects.create_user(
        username=EMAIL,
        email=EMAIL,
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def profile(patient: User) -> PatientProfile:
    """Return the patient's profile."""
    return get_or_create_profile(patient)


@pytest.fixture
def auth_client(client, patient: User):
    """Return a client logged in as the patient."""
    client.force_login(patient)
    return client


@pytest.fixture
def other_patient() -> User:
    """Return a second patient."""
    return User.objects.create_user(
        username="fictitious-pdf-other",
        email="fictitious-pdf-other@example.test",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


def test_pdf_export_returns_a_pdf_attachment(auth_client) -> None:
    """The response is a PDF attachment that browsers never cache."""
    response = auth_client.get(reverse(EXPORT_URL))

    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == 'attachment; filename="ape-scours-record.pdf"'
    assert response["Cache-Control"] == "no-store"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response.content.startswith(b"%PDF")


def test_pdf_export_contains_decrypted_entries(auth_client, profile) -> None:
    """Entries are decrypted in the document, documents listed by name."""
    add_entry(
        profile,
        "allergy",
        {"substance": "fictitious pollen", "severity": "mild"},
        include_in_emergency=True,
    )
    store_document(
        profile,
        SimpleUploadedFile("record.pdf", PDF, content_type="application/pdf"),
    )

    body = auth_client.get(reverse(EXPORT_URL)).content

    assert b"fictitious pollen" in body
    assert b"record.pdf" in body


def test_pdf_export_lists_emergency_accesses(auth_client, profile) -> None:
    """Emergency accesses concerning the patient are described in the PDF."""
    hospital = Hospital.objects.create(
        name="Fictitious PDF Hospital",
        status=Hospital.Status.ACTIVE,
    )
    doctor = DoctorProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-pdf-doctor",
            password=PASSWORD,
            role=User.Role.DOCTOR,
        ),
        hospital=hospital,
    )
    create_emergency_access(
        doctor,
        profile,
        reason=EmergencyAccess.Reason.UNCONSCIOUS,
        comment="fictitious justification",
    )

    body = auth_client.get(reverse(EXPORT_URL)).content

    assert b"Fictitious PDF Hospital" in body
    assert b"fictitious-pdf-doctor" in body


def test_pdf_export_never_contains_secrets(auth_client, patient, profile) -> None:
    """Hashes, keys, card tokens and recovery codes stay out of the PDF."""
    set_secret_code(profile, "482913")
    profile.refresh_from_db()
    card = get_or_create_card(profile)
    codes = generate_recovery_codes(patient)
    grant, raw_code = create_share_grant(profile, scope="read_write")
    grant.refresh_from_db()

    body = auth_client.get(reverse(EXPORT_URL)).content

    for forbidden in (
        profile.secret_code_hash,
        profile.wrapped_data_key,
        card.token,
        grant.code_hash,
        patient.password,
        raw_code,
        *codes,
    ):
        assert forbidden.encode("utf-8") not in body


def test_pdf_export_excludes_other_patients(auth_client, other_patient: User) -> None:
    """Another patient's entries, documents and shares are invisible."""
    other_profile = get_or_create_profile(other_patient)
    add_entry(other_profile, "condition", {"label": "fictitious other condition"})
    store_document(
        other_profile,
        SimpleUploadedFile("other.pdf", PDF, content_type="application/pdf"),
    )
    create_share_grant(other_profile, scope="read")

    body = auth_client.get(reverse(EXPORT_URL)).content

    assert b"fictitious other condition" not in body
    assert b"other.pdf" not in body


def test_pdf_export_works_without_prior_profile(auth_client, patient) -> None:
    """A fresh patient still receives a valid empty PDF."""
    response = auth_client.get(reverse(EXPORT_URL))

    assert response.status_code == 200
    assert response.content.startswith(b"%PDF")
    assert PatientProfile.objects.filter(user=patient).exists()


def test_pdf_export_is_audited(auth_client, patient, profile) -> None:
    """The export is journalled with the patient as actor and target."""
    auth_client.get(reverse(EXPORT_URL))

    entry = AuditLog.objects.get(action="patient.export.pdf")
    assert entry.actor_id == patient.pk
    assert entry.target_type == "patient"
    assert entry.target_id == str(profile.pk)


def test_pdf_export_is_refused_when_audit_fails(auth_client, profile, monkeypatch) -> None:
    """No decrypted datum leaves the server when the audit write fails."""
    add_entry(profile, "allergy", {"substance": "fictitious secret pollen"})

    def refuse(*args, **kwargs):
        raise AuditUnavailable()

    monkeypatch.setattr("apps.patients.api.record_access", refuse)

    response = auth_client.get(reverse(EXPORT_URL))

    assert response.status_code == 503
    assert b"fictitious secret pollen" not in response.content


def test_pdf_export_is_throttled(auth_client) -> None:
    """Mass PDF exports are rate limited."""
    statuses = [auth_client.get(reverse(EXPORT_URL)).status_code for _ in range(11)]

    assert statuses[:10] == [200] * 10
    assert statuses[-1] == 429


def test_only_patients_can_export_pdf(client) -> None:
    """Doctors, administrators and anonymous callers are refused."""
    roles = [
        User.Role.DOCTOR,
        User.Role.HOSPITAL_ADMIN,
        User.Role.SUPER_ADMIN,
    ]
    for index, role in enumerate(roles):
        user = User.objects.create_user(
            username=f"fictitious-pdf-role-{index}",
            password=PASSWORD,
            role=role,
        )
        client.force_login(user)
        assert client.get(reverse(EXPORT_URL)).status_code == 403

    client.logout()
    assert client.get(reverse(EXPORT_URL)).status_code in {401, 403}


def test_pdf_export_keeps_french_layout_by_default(auth_client) -> None:
    """A French account receives the Latin-font PDF."""
    body = auth_client.get(reverse(EXPORT_URL)).content

    assert b"Helvetica" in body
    assert b"Amiri" not in body


def test_pdf_export_renders_arabic_with_shaped_font(auth_client, patient, profile) -> None:
    """An Arabic account receives a PDF with shaped text and the Arabic font."""
    patient.language = User.Language.ARABIC
    patient.save(update_fields=["language"])
    add_entry(
        profile,
        "allergy",
        {"substance": "حساسية تجريبية", "severity": "mild"},
        include_in_emergency=True,
    )
    store_document(
        profile,
        SimpleUploadedFile("record.pdf", PDF, content_type="application/pdf"),
    )
    create_share_grant(profile, scope="read_write")
    hospital = Hospital.objects.create(
        name="Fictitious Arabic Hospital",
        status=Hospital.Status.ACTIVE,
    )
    doctor = DoctorProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-pdf-arabic-doctor",
            password=PASSWORD,
            role=User.Role.DOCTOR,
        ),
        hospital=hospital,
    )
    create_emergency_access(
        doctor,
        profile,
        reason=EmergencyAccess.Reason.UNCONSCIOUS,
        comment="fictitious justification",
    )

    response = auth_client.get(reverse(EXPORT_URL), HTTP_ACCEPT_LANGUAGE="fr")

    assert response.status_code == 200
    assert response.content.startswith(b"%PDF")
    assert b"Amiri" in response.content


def test_arabic_text_is_shaped_for_the_pdf() -> None:
    """Arabic glyphs are reshaped and reordered, and markup stays escaped."""
    from apps.patients.pdf import _markup, _shape

    shaped = _shape("سلام", True)
    assert shaped != "سلام"
    assert all("\ufe70" <= char <= "\ufeff" for char in shaped)
    assert _shape("fictitious", False) == "fictitious"
    assert "<" not in _markup("<b>سلام</b>", True)
    assert _markup("<b>", False) == "&lt;b&gt;"


def test_pdf_labels_are_translated_in_french_and_arabic() -> None:
    """Every PDF label resolves in both catalogs."""
    from django.utils import translation
    from django.utils.translation import gettext

    with translation.override("fr"):
        assert gettext("APE-scours medical record") == "Dossier médical APE-scours"
        assert gettext("Blood group") == "Groupe sanguin"
    with translation.override("ar"):
        assert gettext("APE-scours medical record") == "السجل الطبي APE-scours"
        assert gettext("Blood group") == "فصيلة الدم"
