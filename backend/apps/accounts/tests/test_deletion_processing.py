"""Tests for super-administrator processing of account deletion requests."""

from __future__ import annotations

import base64
from datetime import timedelta

import pytest
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.access.models import EmergencyAccess, ShareGrant
from apps.access.services import create_emergency_access, create_share_grant
from apps.accounts.deletion import file_deletion_request
from apps.accounts.models import AccountDeletionRequest, DeviceSession, User
from apps.audit.api import AuditUnavailable
from apps.audit.models import AuditLog
from apps.documents.models import Document
from apps.documents.services import store_document
from apps.hospitals.models import DoctorProfile, Hospital
from apps.notifications.models import Notification
from apps.notifications.services import deliver_pending
from apps.patients import crypto
from apps.patients.models import EmergencyCard, MedicalEntry, PatientProfile
from apps.patients.services import add_entry, get_or_create_card, get_or_create_profile

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
PATIENT_EMAIL = "fictitious-processing-patient@example.test"
PDF = b"%PDF-1.7 fictitious deletion document"
LIST_URL = "super-deletion-requests"


@pytest.fixture(autouse=True)
def configured_master_key(settings) -> None:
    """Use a deterministic master key in every test."""
    settings.MASTER_KEY = base64.b64encode(b"m" * crypto.KEY_SIZE).decode("ascii")


@pytest.fixture(autouse=True)
def clear_mail() -> None:
    """Start every test with an empty outbox."""
    mail.outbox.clear()


@pytest.fixture
def admin() -> User:
    """Return a super administrator."""
    return User.objects.create_user(
        username="fictitious-processing-admin",
        email="fictitious-processing-admin@example.test",
        password=PASSWORD,
        role=User.Role.SUPER_ADMIN,
    )


@pytest.fixture
def admin_client(client, admin: User):
    """Return a client logged in as the super administrator."""
    client.force_login(admin)
    return client


@pytest.fixture
def patient() -> User:
    """Return a patient with an email address."""
    return User.objects.create_user(
        username="fictitious-processing-patient",
        email=PATIENT_EMAIL,
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def deletion_row(patient: User) -> AccountDeletionRequest:
    """Return a pending deletion request filed by the patient."""
    row, _created = file_deletion_request(patient, "fictitious reason")
    return row


def decision_url(row) -> str:
    """Return the decision URL of one request."""
    return reverse("super-deletion-decision", kwargs={"pk": row.pk})


def execute_url(row) -> str:
    """Return the execution URL of one request."""
    return reverse("super-deletion-execute", kwargs={"pk": row.pk})


def test_admin_lists_requests_with_applicant_details(admin_client, deletion_row) -> None:
    """The super administrator sees every request, newest first."""
    response = admin_client.get(reverse(LIST_URL))

    assert response.status_code == 200
    rows = response.json()["requests"]
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == deletion_row.pk
    assert row["reference"] == deletion_row.reference
    assert row["status"] == AccountDeletionRequest.Status.PENDING
    assert row["reason"] == "fictitious reason"
    assert row["username"] == "fictitious-processing-patient"
    assert row["email"] == PATIENT_EMAIL
    assert row["user_id"] == deletion_row.user_id
    assert AuditLog.objects.filter(action="super.deletion_requests.read").exists()


def test_approval_notifies_without_deleting(admin_client, admin, patient, deletion_row) -> None:
    """Approval records the decision, audits it and queues an email."""
    response = admin_client.post(
        decision_url(deletion_row),
        {"approve": True, "note": "fictitious verified"},
        content_type="application/json",
    )

    assert response.status_code == 200
    body = response.json()["request"]
    assert body["status"] == AccountDeletionRequest.Status.APPROVED
    assert body["decided_by"] == admin.pk
    assert body["decision_note"] == "fictitious verified"
    assert body["decided_at"] is not None
    assert body["completed_at"] is None
    deletion_row.refresh_from_db()
    assert deletion_row.status == AccountDeletionRequest.Status.APPROVED
    assert User.objects.filter(pk=patient.pk).exists()
    assert AuditLog.objects.filter(
        action="account.deletion_approved",
        actor_id=admin.pk,
        target_type="account_deletion_request",
        target_id=str(deletion_row.pk),
    ).exists()

    notification = Notification.objects.get()
    assert notification.kind == Notification.Kind.DELETION_DECIDED
    assert notification.recipient_id == patient.pk
    assert notification.context == {
        "reference": deletion_row.reference,
        "status": "approved",
    }
    assert deliver_pending() == {"sent": 1, "failed": 0, "pending": 0}
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == [PATIENT_EMAIL]
    assert deletion_row.reference in mail.outbox[0].body


def test_rejection_notifies_and_keeps_the_account(
    admin_client, admin, patient, deletion_row
) -> None:
    """Rejection is audited, notifies the patient and deletes nothing."""
    response = admin_client.post(
        decision_url(deletion_row),
        {"approve": False, "note": "fictitious refusal"},
        content_type="application/json",
    )

    assert response.status_code == 200
    assert response.json()["request"]["status"] == AccountDeletionRequest.Status.REJECTED
    assert User.objects.filter(pk=patient.pk).exists()
    assert AuditLog.objects.filter(action="account.deletion_rejected").exists()
    notification = Notification.objects.get()
    assert notification.context["status"] == "rejected"
    deliver_pending()
    assert len(mail.outbox) == 1
    assert deletion_row.reference in mail.outbox[0].body

    assert admin_client.post(execute_url(deletion_row)).status_code == 404
    deletion_row.refresh_from_db()
    assert deletion_row.status == AccountDeletionRequest.Status.REJECTED
    assert User.objects.filter(pk=patient.pk).exists()


def test_execution_requires_approval(admin_client, patient, deletion_row) -> None:
    """A pending or rejected request cannot be executed."""
    first = admin_client.post(execute_url(deletion_row))
    assert first.status_code == 404

    admin_client.post(
        decision_url(deletion_row),
        {"approve": False},
        content_type="application/json",
    )
    second = admin_client.post(execute_url(deletion_row))

    assert second.status_code == 404
    assert User.objects.filter(pk=patient.pk).exists()


def test_execution_deletes_account_and_medical_data(
    admin_client, admin, patient, deletion_row
) -> None:
    """Executing an approved request erases the account, its data and sessions."""
    profile = get_or_create_profile(patient)
    add_entry(profile, MedicalEntry.EntryType.ALLERGY, {"substance": "fictitious-pollen"})
    store_document(
        profile,
        SimpleUploadedFile("fictitious-record.pdf", PDF, content_type="application/pdf"),
    )
    get_or_create_card(profile)
    create_share_grant(profile, scope=ShareGrant.Scope.READ)
    hospital = Hospital.objects.create(
        name="Fictitious Deletion Hospital",
        status=Hospital.Status.ACTIVE,
    )
    doctor = DoctorProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-deletion-doctor",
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
    DeviceSession.objects.create(
        user=patient,
        session_key_hash="fictitious-session-hash",
        expires_at=timezone.now() + timedelta(hours=1),
    )
    patient_pk = patient.pk
    profile_pk = profile.pk

    admin_client.post(
        decision_url(deletion_row),
        {"approve": True},
        content_type="application/json",
    )
    response = admin_client.post(execute_url(deletion_row))

    assert response.status_code == 200
    body = response.json()["request"]
    assert body["status"] == AccountDeletionRequest.Status.COMPLETED
    assert body["completed_at"] is not None
    assert body["user_id"] is None
    assert body["username"] is None
    assert body["email"] is None

    assert not User.objects.filter(pk=patient_pk).exists()
    assert not PatientProfile.objects.filter(pk=profile_pk).exists()
    assert not MedicalEntry.objects.filter(patient_id=profile_pk).exists()
    assert not Document.objects.filter(patient_id=profile_pk).exists()
    assert not EmergencyCard.objects.filter(patient_id=profile_pk).exists()
    assert not ShareGrant.objects.filter(patient_id=profile_pk).exists()
    assert not EmergencyAccess.objects.filter(patient_id=profile_pk).exists()
    assert not DeviceSession.objects.filter(user_id=patient_pk).exists()

    deletion_row.refresh_from_db()
    assert deletion_row.status == AccountDeletionRequest.Status.COMPLETED
    assert deletion_row.user_id is None
    audit = AuditLog.objects.get(action="account.deletion_completed")
    assert audit.actor_id == admin.pk
    assert audit.actor_role == User.Role.SUPER_ADMIN
    assert audit.target_type == "account_deletion_request"
    assert audit.target_id == str(deletion_row.pk)
    # The appended earlier audit entries survive the account deletion.
    assert AuditLog.objects.filter(action="patient.deletion_requested").exists()


def test_unknown_or_already_decided_request_is_not_found(admin_client, deletion_row) -> None:
    """Unknown ids and stale states answer with a generic 404."""
    assert (
        admin_client.post(
            reverse("super-deletion-decision", kwargs={"pk": 999999}),
            {"approve": True},
            content_type="application/json",
        ).status_code
        == 404
    )
    admin_client.post(
        decision_url(deletion_row),
        {"approve": True},
        content_type="application/json",
    )
    second = admin_client.post(
        decision_url(deletion_row),
        {"approve": False},
        content_type="application/json",
    )
    assert second.status_code == 404


def test_only_super_admin_reaches_the_endpoints(client, patient, deletion_row) -> None:
    """Patients, doctors, hospital administrators and anonymous callers are refused."""
    url = reverse(LIST_URL)
    assert client.get(url).status_code in {401, 403}
    assert client.post(
        decision_url(deletion_row), {"approve": True}, content_type="application/json"
    ).status_code in {401, 403}
    assert client.post(execute_url(deletion_row)).status_code in {401, 403}

    for index, role in enumerate([User.Role.PATIENT, User.Role.DOCTOR, User.Role.HOSPITAL_ADMIN]):
        user = User.objects.create_user(
            username=f"fictitious-deletion-role-{index}",
            password=PASSWORD,
            role=role,
        )
        client.force_login(user)
        assert client.get(url).status_code == 403
        assert (
            client.post(
                decision_url(deletion_row),
                {"approve": True},
                content_type="application/json",
            ).status_code
            == 403
        )
        assert client.post(execute_url(deletion_row)).status_code == 403
    deletion_row.refresh_from_db()
    assert deletion_row.status == AccountDeletionRequest.Status.PENDING


def test_audit_failure_rolls_back_the_decision(
    admin_client, patient, deletion_row, monkeypatch
) -> None:
    """No decision or notice is stored when the audit write fails."""

    def refuse(*args, **kwargs):
        raise AuditUnavailable()

    monkeypatch.setattr("apps.accounts.deletion.record_access", refuse)

    response = admin_client.post(
        decision_url(deletion_row),
        {"approve": True},
        content_type="application/json",
    )

    assert response.status_code == 503
    deletion_row.refresh_from_db()
    assert deletion_row.status == AccountDeletionRequest.Status.PENDING
    assert deletion_row.decided_at is None
    assert Notification.objects.count() == 0
    assert User.objects.filter(pk=patient.pk).exists()


def test_audit_failure_rolls_back_the_execution(
    admin_client, patient, deletion_row, monkeypatch
) -> None:
    """No account is erased when the completion cannot be journalised."""
    admin_client.post(
        decision_url(deletion_row),
        {"approve": True},
        content_type="application/json",
    )

    def refuse(*args, **kwargs):
        raise AuditUnavailable()

    monkeypatch.setattr("apps.accounts.deletion.record_access", refuse)

    response = admin_client.post(execute_url(deletion_row))

    assert response.status_code == 503
    deletion_row.refresh_from_db()
    assert deletion_row.status == AccountDeletionRequest.Status.APPROVED
    assert deletion_row.user_id == patient.pk
    assert User.objects.filter(pk=patient.pk).exists()
