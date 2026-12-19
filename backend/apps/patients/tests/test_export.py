"""Tests for the portable patient record export (PAT-05)."""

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
EMAIL = "fictitious-export-patient@example.test"
PDF = b"%PDF-1.7 fictitious medical document"
EXPORT_URL = "patient-export"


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
        username="fictitious-export-other",
        email="fictitious-export-other@example.test",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


def test_export_returns_the_decrypted_record(auth_client, profile) -> None:
    """Entries are decrypted for their owner, documents listed by metadata."""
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
    grant, raw_code = create_share_grant(profile, scope="read")

    response = auth_client.get(reverse(EXPORT_URL))

    assert response.status_code == 200
    assert response["Content-Disposition"] == (f'attachment; filename="dossier-{profile.pk}.json"')
    assert response["Cache-Control"] == "no-store"
    assert response["X-Content-Type-Options"] == "nosniff"
    body = response.json()
    assert body["format"] == "ape-scours.export/v1"
    assert body["account"]["username"] == EMAIL
    assert body["account"]["email"] == EMAIL
    assert len(body["entries"]) == 1
    entry = body["entries"][0]
    assert entry["entry_type"] == "allergy"
    assert entry["payload"] == {"substance": "fictitious pollen", "severity": "mild"}
    assert entry["include_in_emergency"] is True
    assert len(body["documents"]) == 1
    document = body["documents"][0]
    assert document["name"] == "record.pdf"
    assert document["mime"] == "application/pdf"
    assert document["size"] == len(PDF)
    assert "content" not in document
    assert len(body["shares"]) == 1
    assert body["shares"][0]["id"] == grant.pk
    assert body["shares"][0]["scope"] == "read"
    assert raw_code not in response.content.decode("utf-8")


def test_export_lists_emergency_accesses(auth_client, profile) -> None:
    """Emergency accesses concerning the patient are described in the export."""
    hospital = Hospital.objects.create(
        name="Fictitious Export Hospital",
        status=Hospital.Status.ACTIVE,
    )
    doctor = DoctorProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-export-doctor",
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

    body = auth_client.get(reverse(EXPORT_URL)).json()

    assert len(body["emergency_accesses"]) == 1
    access = body["emergency_accesses"][0]
    assert access["reason"] == "unconscious"
    assert access["hospital"] == "Fictitious Export Hospital"
    assert access["doctor_username"] == "fictitious-export-doctor"
    assert access["comment"] == "fictitious justification"


def test_export_never_contains_secrets(auth_client, patient, profile) -> None:
    """Hashes, keys, card tokens and recovery codes stay out of the export."""
    set_secret_code(profile, "482913")
    profile.refresh_from_db()
    card = get_or_create_card(profile)
    codes = generate_recovery_codes(patient)
    grant, raw_code = create_share_grant(profile, scope="read_write")
    grant.refresh_from_db()

    response = auth_client.get(reverse(EXPORT_URL))

    text = response.content.decode("utf-8")
    assert profile.secret_code_hash not in text
    assert profile.wrapped_data_key not in text
    assert card.token not in text
    assert grant.code_hash not in text
    assert patient.password not in text
    for code in codes:
        assert code not in text
    for forbidden in (
        "secret_code_hash",
        "wrapped_data_key",
        "code_hash",
        "password",
        "cards",
    ):
        assert forbidden not in text


def test_export_excludes_other_patients(auth_client, other_patient: User) -> None:
    """Another patient's entries, documents and shares are invisible."""
    other_profile = get_or_create_profile(other_patient)
    add_entry(other_profile, "condition", {"label": "fictitious other condition"})
    store_document(
        other_profile,
        SimpleUploadedFile("other.pdf", PDF, content_type="application/pdf"),
    )
    create_share_grant(other_profile, scope="read")

    body = auth_client.get(reverse(EXPORT_URL)).json()

    text = str(body)
    assert "fictitious other condition" not in text
    assert "other.pdf" not in text
    assert body["entries"] == []
    assert body["documents"] == []
    assert body["shares"] == []


def test_export_works_without_prior_profile(auth_client, patient) -> None:
    """A fresh patient still receives a valid empty export."""
    response = auth_client.get(reverse(EXPORT_URL))

    assert response.status_code == 200
    body = response.json()
    assert body["entries"] == []
    assert body["documents"] == []
    assert body["shares"] == []
    assert body["emergency_accesses"] == []
    assert PatientProfile.objects.filter(user=patient).exists()


def test_export_is_audited(auth_client, patient, profile) -> None:
    """The export is journalled with the patient as actor and target."""
    auth_client.get(reverse(EXPORT_URL))

    entry = AuditLog.objects.get(action="patient.export")
    assert entry.actor_id == patient.pk
    assert entry.target_type == "patient"
    assert entry.target_id == str(profile.pk)


def test_export_is_refused_when_audit_fails(auth_client, profile, monkeypatch) -> None:
    """No decrypted datum leaves the server when the audit write fails."""
    add_entry(profile, "allergy", {"substance": "fictitious secret pollen"})

    def refuse(*args, **kwargs):
        raise AuditUnavailable()

    monkeypatch.setattr("apps.patients.api.record_access", refuse)

    response = auth_client.get(reverse(EXPORT_URL))

    assert response.status_code == 503
    assert b"fictitious secret pollen" not in response.content


def test_export_is_throttled(auth_client) -> None:
    """Mass exports are rate limited."""
    statuses = [auth_client.get(reverse(EXPORT_URL)).status_code for _ in range(11)]

    assert statuses[:10] == [200] * 10
    assert statuses[-1] == 429


def test_only_patients_can_export(client) -> None:
    """Doctors, administrators and anonymous callers are refused."""
    roles = [
        User.Role.DOCTOR,
        User.Role.HOSPITAL_ADMIN,
        User.Role.SUPER_ADMIN,
    ]
    for index, role in enumerate(roles):
        user = User.objects.create_user(
            username=f"fictitious-export-role-{index}",
            password=PASSWORD,
            role=role,
        )
        client.force_login(user)
        assert client.get(reverse(EXPORT_URL)).status_code == 403

    client.logout()
    assert client.get(reverse(EXPORT_URL)).status_code in {401, 403}
