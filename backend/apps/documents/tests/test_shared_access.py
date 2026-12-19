"""Tests for doctor access to patient documents during a consented share."""

from __future__ import annotations

import base64
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.access.models import EmergencyAccess, ShareGrant
from apps.access.services import (
    create_emergency_access,
    create_share_grant,
    redeem_share_grant,
    revoke_share_grant,
)
from apps.accounts.models import User
from apps.audit.api import AuditUnavailable
from apps.audit.models import AuditLog
from apps.documents.services import store_document
from apps.hospitals.models import DoctorProfile, Hospital
from apps.patients import crypto
from apps.patients.services import get_or_create_profile

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
PDF = b"%PDF-1.7 fictitious shared document"


@pytest.fixture(autouse=True)
def configured_master_key(settings) -> None:
    """Use a deterministic master key in every test."""
    settings.MASTER_KEY = base64.b64encode(b"m" * crypto.KEY_SIZE).decode("ascii")


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh throttle counter."""
    cache.clear()


@pytest.fixture
def hospital() -> Hospital:
    """Return an active hospital."""
    return Hospital.objects.create(name="Fictitious Docs Hospital", status=Hospital.Status.ACTIVE)


@pytest.fixture
def doctor(hospital: Hospital) -> DoctorProfile:
    """Return a persisted doctor."""
    return DoctorProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-docs-doctor",
            password=PASSWORD,
            role=User.Role.DOCTOR,
        ),
        hospital=hospital,
    )


@pytest.fixture
def other_doctor(hospital: Hospital) -> DoctorProfile:
    """Return a second persisted doctor."""
    return DoctorProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-other-docs-doctor",
            password=PASSWORD,
            role=User.Role.DOCTOR,
        ),
        hospital=hospital,
    )


@pytest.fixture
def patient():
    """Return a patient profile holding one document."""
    user = User.objects.create_user(
        username="fictitious-docs-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    profile = get_or_create_profile(user)
    store_document(
        profile,
        SimpleUploadedFile("fictitious-report.pdf", PDF, content_type="application/pdf"),
    )
    return profile


@pytest.fixture
def doctor_client(client, doctor: DoctorProfile):
    """Return a client logged in as the first doctor."""
    client.force_login(doctor.user)
    return client


def list_url(patient) -> str:
    """Return the document listing URL for that patient."""
    return reverse("doctor-patient-documents", kwargs={"patient_id": patient.pk})


def detail_url(patient, document) -> str:
    """Return the document download URL for that patient."""
    return reverse(
        "doctor-patient-document-detail",
        kwargs={"patient_id": patient.pk, "uid": document.uid},
    )


def bind_share(patient, doctor: DoctorProfile, scope: str) -> ShareGrant:
    """Create and redeem a share for the doctor."""
    grant, raw_code = create_share_grant(patient, scope=scope)
    return redeem_share_grant(raw_code, doctor)


def test_share_lists_and_downloads_documents(doctor_client, doctor: DoctorProfile, patient) -> None:
    """A consented share exposes document metadata and bytes, both journalled."""
    grant = bind_share(patient, doctor, ShareGrant.Scope.READ)
    document = patient.documents.get()

    listing = doctor_client.get(list_url(patient))
    download = doctor_client.get(detail_url(patient, document))

    assert listing.status_code == 200
    rows = listing.json()
    assert len(rows) == 1
    assert rows[0]["uid"] == str(document.uid)
    assert rows[0]["name"] == "fictitious-report.pdf"
    assert rows[0]["mime"] == "application/pdf"
    assert rows[0]["size"] == len(PDF)

    assert download.status_code == 200
    assert download.content == PDF
    assert download["Content-Type"] == "application/pdf"
    assert download["Cache-Control"] == "no-store"
    assert download["X-Content-Type-Options"] == "nosniff"
    assert "fictitious-report.pdf" in download["Content-Disposition"]

    list_audit = AuditLog.objects.get(action="doctor.document.list")
    assert list_audit.actor_id == doctor.user.pk
    assert list_audit.target_type == "share_grant"
    assert list_audit.target_id == str(grant.pk)
    download_audit = AuditLog.objects.get(action="doctor.document.download")
    assert download_audit.actor_id == doctor.user.pk
    assert download_audit.target_type == "document"
    assert download_audit.target_id == str(document.uid)


def test_read_write_share_also_allows_document_access(
    doctor_client, doctor: DoctorProfile, patient
) -> None:
    """A read-write share includes documents in read-only mode."""
    bind_share(patient, doctor, ShareGrant.Scope.READ_WRITE)

    assert doctor_client.get(list_url(patient)).status_code == 200


def test_emergency_access_never_opens_documents(
    doctor_client, doctor: DoctorProfile, patient
) -> None:
    """Break-glass access covers the emergency sheet only, never documents."""
    create_emergency_access(
        doctor,
        patient,
        reason=EmergencyAccess.Reason.UNCONSCIOUS,
        comment="fictitious justification",
    )
    document = patient.documents.get()

    listing = doctor_client.get(list_url(patient))
    download = doctor_client.get(detail_url(patient, document))

    assert listing.status_code == 404
    assert download.status_code == 404
    assert listing.content.find(b"fictitious-report") == -1
    assert PDF not in download.content
    assert AuditLog.objects.filter(action="doctor.access.denied").count() >= 1


def test_no_share_refuses_documents(doctor_client, patient) -> None:
    """Without a share, documents are invisible."""
    document = patient.documents.get()

    assert doctor_client.get(list_url(patient)).status_code == 404
    assert doctor_client.get(detail_url(patient, document)).status_code == 404


def test_revoked_share_refuses_documents(doctor_client, doctor: DoctorProfile, patient) -> None:
    """Revocation cuts document access immediately."""
    grant = bind_share(patient, doctor, ShareGrant.Scope.READ)
    revoke_share_grant(patient.user, grant)
    document = patient.documents.get()

    assert doctor_client.get(list_url(patient)).status_code == 404
    assert doctor_client.get(detail_url(patient, document)).status_code == 404


def test_expired_share_refuses_documents(doctor_client, doctor: DoctorProfile, patient) -> None:
    """An expired share no longer exposes documents."""
    grant = bind_share(patient, doctor, ShareGrant.Scope.READ)
    ShareGrant.objects.filter(pk=grant.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
    document = patient.documents.get()

    assert doctor_client.get(list_url(patient)).status_code == 404
    assert doctor_client.get(detail_url(patient, document)).status_code == 404


def test_another_doctor_cannot_read_the_share_documents(
    doctor_client, other_doctor: DoctorProfile, patient
) -> None:
    """The share binds to the doctor who redeemed it."""
    bind_share(patient, other_doctor, ShareGrant.Scope.READ)
    document = patient.documents.get()

    assert doctor_client.get(list_url(patient)).status_code == 404
    assert doctor_client.get(detail_url(patient, document)).status_code == 404


def test_document_of_another_patient_is_not_found(
    doctor_client, doctor: DoctorProfile, patient
) -> None:
    """The patient identifier scopes the document lookup."""
    other_user = User.objects.create_user(
        username="fictitious-docs-other-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    other_profile = get_or_create_profile(other_user)
    other_document = store_document(
        other_profile,
        SimpleUploadedFile("fictitious-other.pdf", PDF, content_type="application/pdf"),
    )
    bind_share(patient, doctor, ShareGrant.Scope.READ)

    response = doctor_client.get(detail_url(patient, other_document))

    assert response.status_code == 404
    assert PDF not in response.content


def test_suspended_hospital_blocks_document_access(
    doctor_client, doctor: DoctorProfile, patient
) -> None:
    """A suspended hospital cuts document access."""
    bind_share(patient, doctor, ShareGrant.Scope.READ)
    doctor.hospital.status = Hospital.Status.SUSPENDED
    doctor.hospital.save(update_fields=["status"])
    document = patient.documents.get()

    assert doctor_client.get(list_url(patient)).status_code == 403
    assert doctor_client.get(detail_url(patient, document)).status_code == 403


def test_patient_and_anonymous_are_refused(client, patient) -> None:
    """Only doctors reach the shared document endpoints."""
    document = patient.documents.get()
    assert client.get(list_url(patient)).status_code in {401, 403}
    assert client.get(detail_url(patient, document)).status_code in {401, 403}

    client.force_login(patient.user)
    assert client.get(list_url(patient)).status_code == 403
    assert client.get(detail_url(patient, document)).status_code == 403


def test_audit_failure_prevents_download(
    doctor_client, doctor: DoctorProfile, patient, monkeypatch
) -> None:
    """No document byte leaves the server when the audit write fails."""
    bind_share(patient, doctor, ShareGrant.Scope.READ)
    document = patient.documents.get()

    def refuse(*args, **kwargs):
        raise AuditUnavailable()

    monkeypatch.setattr("apps.documents.api.record_access", refuse)

    listing = doctor_client.get(list_url(patient))
    download = doctor_client.get(detail_url(patient, document))

    assert listing.status_code == 503
    assert download.status_code == 503
    assert PDF not in listing.content
    assert PDF not in download.content
