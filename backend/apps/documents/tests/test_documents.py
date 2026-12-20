"""Tests for encrypted patient documents (PAT-04)."""

from __future__ import annotations

import base64

import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.accounts.models import User
from apps.audit.api import AuditUnavailable
from apps.audit.models import AuditLog
from apps.documents import antivirus
from apps.documents.models import Document
from apps.documents.services import (
    read_content,
    read_metadata,
    sanitize_name,
)
from apps.patients import crypto
from apps.patients.models import PatientProfile

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
PDF = b"%PDF-1.7 fictitious medical document"
JPEG = b"\xff\xd8\xff\xe0 fictitious image"
PNG = b"\x89PNG\r\n\x1a\nfictitious image"


@pytest.fixture(autouse=True)
def configured_master_key(settings) -> None:
    """Use a deterministic master key in every test."""
    settings.MASTER_KEY = base64.b64encode(b"m" * crypto.KEY_SIZE).decode("ascii")
    settings.CLAMAV_HOST = ""


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh upload counter."""
    cache.clear()


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-document-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def other_patient() -> User:
    """Return a second persisted patient."""
    return User.objects.create_user(
        username="fictitious-document-other",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def auth_client(client, patient: User):
    """Return a client logged in as the patient."""
    client.force_login(patient)
    return client


def upload(
    client,
    name: str = "record.pdf",
    content: bytes = PDF,
    content_type: str = "application/pdf",
):
    """Post a multipart upload."""
    return client.post(
        reverse("patient-documents"),
        {"file": SimpleUploadedFile(name, content, content_type=content_type)},
    )


def upload_document(client) -> Document:
    """Upload a PDF and return the stored row."""
    response = upload(client)
    assert response.status_code == 201
    return Document.objects.get(uid=response.json()["uid"])


def test_upload_encrypts_content_and_metadata(auth_client) -> None:
    """Nothing readable is stored, and the owner gets the metadata back."""
    response = upload(auth_client)

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "record.pdf"
    assert body["mime"] == "application/pdf"
    assert body["size"] == len(PDF)
    assert body["uid"]

    document = Document.objects.get(uid=body["uid"])
    assert PDF not in document.ciphertext.encode("utf-8")
    assert b"fictitious".decode() not in document.ciphertext
    assert "record.pdf" not in document.metadata
    assert read_content(document) == PDF
    assert read_metadata(document) == {
        "name": "record.pdf",
        "mime": "application/pdf",
    }
    assert AuditLog.objects.filter(action="patient.document.create").exists()


@pytest.mark.parametrize(
    ("name", "content", "mime"),
    [
        ("photo.jpg", JPEG, "image/jpeg"),
        ("photo.png", PNG, "image/png"),
    ],
)
def test_images_are_accepted(auth_client, name, content, mime) -> None:
    """JPEG and PNG are recognised from their magic bytes."""
    response = upload(auth_client, name=name, content=content, content_type=mime)

    assert response.status_code == 201
    assert response.json()["mime"] == mime


def test_fake_pdf_is_refused(auth_client) -> None:
    """The declared content type and extension do not matter."""
    response = upload(auth_client, name="record.pdf", content=b"not a real pdf")

    assert response.status_code == 400
    assert "file" in response.json()
    assert not Document.objects.exists()


def test_empty_file_is_refused(auth_client) -> None:
    """An empty upload stores nothing."""
    response = upload(auth_client, content=b"")

    assert response.status_code == 400
    assert not Document.objects.exists()


def test_oversized_file_is_refused(auth_client, monkeypatch) -> None:
    """The size cap is enforced before anything is stored."""
    monkeypatch.setattr("apps.documents.services.MAX_DOCUMENT_SIZE", 8)

    response = upload(auth_client, content=b"%PDF-1.7" + b"x" * 8)

    assert response.status_code == 400
    assert not Document.objects.exists()


def test_name_is_sanitized_at_storage(auth_client) -> None:
    """A hostile or messy name becomes a plain display name."""
    response = upload(auth_client, name="record.pdf")

    assert response.status_code == 201
    assert response.json()["name"] == "record.pdf"
    assert sanitize_name("..\\..\\evil.pdf", "application/pdf") == "evil.pdf"
    assert sanitize_name("\x00\n.pdf", "application/pdf") == "document.pdf"


def test_list_returns_only_own_documents(auth_client, patient, other_patient) -> None:
    """Another patient's documents are invisible."""
    upload_document(auth_client)

    auth_client.force_login(other_patient)
    assert upload(auth_client, name="other.pdf").status_code == 201
    assert len(auth_client.get(reverse("patient-documents")).json()) == 1

    auth_client.force_login(patient)
    body = auth_client.get(reverse("patient-documents")).json()
    assert len(body) == 1
    assert body[0]["name"] == "record.pdf"
    assert "ciphertext" not in body[0]
    assert "metadata" not in body[0]


def test_download_returns_the_bytes_and_audits(auth_client) -> None:
    """The owner downloads the decrypted file and the read is journalled."""
    document = upload_document(auth_client)

    response = auth_client.get(reverse("patient-document-detail", args=[document.uid]))

    assert response.status_code == 200
    assert response.content == PDF
    assert response["Content-Type"] == "application/pdf"
    assert "attachment" in response["Content-Disposition"]
    assert "record.pdf" in response["Content-Disposition"]
    assert response["X-Content-Type-Options"] == "nosniff"
    entry = AuditLog.objects.get(action="patient.document.download")
    assert entry.target_id == str(document.uid)


def test_download_of_another_patient_is_a_404(auth_client, other_patient: User) -> None:
    """Someone else's document is not even acknowledged."""
    document = upload_document(auth_client)

    auth_client.force_login(other_patient)
    response = auth_client.get(reverse("patient-document-detail", args=[document.uid]))

    assert response.status_code == 404
    assert response.content != PDF
    assert not AuditLog.objects.filter(
        action="patient.document.download", actor_id=other_patient.pk
    ).exists()


def test_delete_removes_the_document(auth_client) -> None:
    """The owner deletes the row, ciphertext included."""
    document = upload_document(auth_client)

    response = auth_client.delete(reverse("patient-document-detail", args=[document.uid]))

    assert response.status_code == 204
    assert not Document.objects.filter(uid=document.uid).exists()
    assert AuditLog.objects.filter(action="patient.document.delete").exists()


def test_delete_of_another_patient_is_a_404(auth_client, other_patient: User) -> None:
    """A stranger cannot delete someone else's document."""
    document = upload_document(auth_client)

    auth_client.force_login(other_patient)
    response = auth_client.delete(reverse("patient-document-detail", args=[document.uid]))

    assert response.status_code == 404
    assert Document.objects.filter(uid=document.uid).exists()


def test_only_patients_reach_documents(client) -> None:
    """Doctors, administrators and anonymous callers are refused."""
    roles = [
        User.Role.DOCTOR,
        User.Role.HOSPITAL_ADMIN,
        User.Role.SUPER_ADMIN,
    ]
    for index, role in enumerate(roles):
        user = User.objects.create_user(
            username=f"fictitious-document-role-{index}",
            password=PASSWORD,
            role=role,
        )
        client.force_login(user)
        assert client.get(reverse("patient-documents")).status_code == 403
        assert upload(client).status_code == 403

    client.logout()
    assert client.get(reverse("patient-documents")).status_code in {401, 403}


def test_ciphertext_is_bound_to_its_patient(auth_client, other_patient: User) -> None:
    """Reassigning a row to another patient makes it undecryptable."""
    document = upload_document(auth_client)
    other_profile = PatientProfile.objects.create(
        user=other_patient,
        wrapped_data_key=crypto.wrap_data_key(crypto.generate_data_key()),
    )
    Document.objects.filter(pk=document.pk).update(patient=other_profile)
    document.refresh_from_db()

    with pytest.raises(crypto.EncryptionError):
        read_content(document)


def test_audit_failure_refuses_the_download(auth_client, monkeypatch) -> None:
    """No byte leaves when the access cannot be journalled."""
    document = upload_document(auth_client)

    def refuse(*args, **kwargs):
        raise AuditUnavailable()

    monkeypatch.setattr("apps.documents.api.record_access", refuse)

    response = auth_client.get(reverse("patient-document-detail", args=[document.uid]))

    assert response.status_code == 503
    assert PDF not in response.content


def test_audit_never_receives_the_content_or_the_name(auth_client) -> None:
    """The journal only holds the neutral identifier."""
    document = upload_document(auth_client)
    auth_client.get(reverse("patient-document-detail", args=[document.uid]))

    logged = str(
        list(
            AuditLog.objects.values("actor_role", "action", "target_type", "target_id", "metadata")
        )
    )
    assert "fictitious medical" not in logged
    assert "record.pdf" not in logged


def test_upload_is_throttled(auth_client) -> None:
    """Mass uploads are rate limited."""
    statuses = [upload(auth_client).status_code for _ in range(21)]

    assert statuses[-1] == 429


def test_listing_is_not_throttled(auth_client) -> None:
    """Reading the document list does not consume the upload quota."""
    for _ in range(25):
        assert auth_client.get(reverse("patient-documents")).status_code == 200

    assert upload(auth_client).status_code == 201


def test_infected_document_is_refused_before_storage(auth_client, monkeypatch) -> None:
    """A malicious document is rejected and never encrypted or stored."""

    def reject(_data: bytes) -> None:
        raise antivirus.VirusDetected("fictitious")

    monkeypatch.setattr("apps.documents.services.antivirus.scan", reject)

    response = upload(auth_client)

    assert response.status_code == 400
    assert "file" in response.json()
    assert not Document.objects.exists()


def test_antivirus_outage_fails_closed(auth_client, monkeypatch) -> None:
    """A configured scanner outage returns 503 instead of storing the upload."""

    def unavailable(_data: bytes) -> None:
        raise antivirus.AntivirusUnavailable("fictitious outage")

    monkeypatch.setattr("apps.documents.services.antivirus.scan", unavailable)

    response = upload(auth_client)

    assert response.status_code == 503
    assert "detail" in response.json()
    assert not Document.objects.exists()
