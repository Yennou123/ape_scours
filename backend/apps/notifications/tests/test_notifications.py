"""Tests for emergency access notifications (PAT-09)."""

from __future__ import annotations

import pytest
from apps.access.models import EmergencyAccess
from apps.access.services import close_emergency_access, create_emergency_access
from apps.accounts.models import User
from apps.hospitals.models import DoctorProfile, Hospital
from apps.notifications.models import Notification
from apps.notifications.services import (
    ERROR_NO_ADDRESS,
    ERROR_TRANSPORT,
    MAX_SEND_ATTEMPTS,
    deliver_pending,
    render,
)
from apps.patients.models import PatientProfile
from django.core import mail
from django.core.management import call_command
from django.utils import timezone

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
PATIENT_EMAIL = "fictitious-notified@example.test"


@pytest.fixture(autouse=True)
def local_email(settings) -> None:
    """Send mail to memory and start with an empty outbox."""
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    mail.outbox.clear()


@pytest.fixture
def hospital() -> Hospital:
    """Return an active hospital."""
    return Hospital.objects.create(
        name="Fictitious Notification Hospital",
        status=Hospital.Status.ACTIVE,
    )


@pytest.fixture
def doctor(hospital: Hospital) -> DoctorProfile:
    """Return a doctor of the hospital."""
    user = User.objects.create_user(
        username="fictitious-notification-doctor",
        password=PASSWORD,
        role=User.Role.DOCTOR,
    )
    return DoctorProfile.objects.create(user=user, hospital=hospital)


@pytest.fixture
def patient() -> PatientProfile:
    """Return a patient with an address."""
    user = User.objects.create_user(
        username="fictitious-notification-patient",
        email=PATIENT_EMAIL,
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    return PatientProfile.objects.create(user=user, wrapped_data_key="v1:fictitious")


def open_access(doctor: DoctorProfile, patient: PatientProfile) -> EmergencyAccess:
    """Open a break-glass access, which must queue a notice."""
    return create_emergency_access(
        doctor,
        patient,
        reason=EmergencyAccess.Reason.UNCONSCIOUS,
        comment="fictitious justification that must not be mailed",
    )


def test_emergency_access_queues_one_patient_notice(
    doctor: DoctorProfile, patient: PatientProfile
) -> None:
    """The access writes a pending notice for the patient only."""
    access = open_access(doctor, patient)

    notification = Notification.objects.get()
    assert notification.recipient == patient.user
    assert notification.kind == Notification.Kind.EMERGENCY_ACCESS
    assert notification.status == Notification.Status.PENDING
    assert notification.attempts == 0
    assert notification.sent_at is None
    assert notification.context == {
        "hospital": "Fictitious Notification Hospital",
        "reason": EmergencyAccess.Reason.UNCONSCIOUS,
        "started_at": access.started_at.isoformat(),
    }
    assert "comment" not in notification.context
    assert "fictitious justification" not in str(notification.context)


def test_rendering_contains_no_medical_content(
    doctor: DoctorProfile, patient: PatientProfile
) -> None:
    """The rendered message names the hospital only."""
    open_access(doctor, patient)

    subject, body = render(Notification.objects.get())

    assert subject
    assert "Fictitious Notification Hospital" in body
    assert "fictitious justification" not in body


def test_delivery_sends_the_email(doctor: DoctorProfile, patient: PatientProfile) -> None:
    """The worker delivers a pending notice and marks it sent."""
    open_access(doctor, patient)

    stats = deliver_pending()

    assert stats == {"sent": 1, "failed": 0, "pending": 0}
    notification = Notification.objects.get()
    assert notification.status == Notification.Status.SENT
    assert notification.sent_at is not None
    assert notification.attempts == 1
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == [PATIENT_EMAIL]
    assert "Fictitious Notification Hospital" in mail.outbox[0].body


def test_delivery_is_idempotent(doctor: DoctorProfile, patient: PatientProfile) -> None:
    """A second run sends nothing."""
    open_access(doctor, patient)
    assert deliver_pending()["sent"] == 1

    assert deliver_pending() == {"sent": 0, "failed": 0, "pending": 0}
    assert len(mail.outbox) == 1


def test_missing_address_fails_without_sending(
    doctor: DoctorProfile, patient: PatientProfile
) -> None:
    """An account without an address is a final failure, not a crash."""
    patient.user.email = ""
    patient.user.save(update_fields=["email"])
    open_access(doctor, patient)

    stats = deliver_pending()

    assert stats["failed"] == 1
    notification = Notification.objects.get()
    assert notification.status == Notification.Status.FAILED
    assert notification.last_error == ERROR_NO_ADDRESS
    assert not mail.outbox


def test_transport_failure_is_retried_then_given_up(
    doctor: DoctorProfile, patient: PatientProfile, monkeypatch
) -> None:
    """A mail outage keeps the notice pending until the attempt cap."""

    def refuse(**kwargs):
        raise OSError("fictitious SMTP outage")

    monkeypatch.setattr("apps.notifications.services.send_mail", refuse)
    open_access(doctor, patient)

    first = deliver_pending()
    notification = Notification.objects.get()
    assert first["pending"] == 1
    assert notification.status == Notification.Status.PENDING
    assert notification.attempts == 1
    assert notification.last_error == ERROR_TRANSPORT

    for _ in range(MAX_SEND_ATTEMPTS - 1):
        deliver_pending()

    notification.refresh_from_db()
    assert notification.status == Notification.Status.FAILED
    assert notification.attempts == MAX_SEND_ATTEMPTS
    assert not mail.outbox


def test_management_command_delivers(
    doctor: DoctorProfile, patient: PatientProfile, capsys
) -> None:
    """The cron entry point reports neutral counters."""
    open_access(doctor, patient)

    call_command("send_notifications")

    captured = capsys.readouterr()
    assert captured.out.strip() == "sent=1 failed=0 pending=0"
    assert len(mail.outbox) == 1


def test_notification_failure_never_blocks_care(
    doctor: DoctorProfile, patient: PatientProfile, monkeypatch
) -> None:
    """An outbox bug does not prevent the emergency access."""

    def broken(access):
        raise RuntimeError("fictitious outbox outage")

    monkeypatch.setattr(
        "apps.access.services.queue_emergency_access_notification",
        broken,
    )

    access = open_access(doctor, patient)

    assert access.pk is not None
    assert EmergencyAccess.objects.filter(pk=access.pk, ended_at__isnull=True).exists()
    assert not Notification.objects.exists()


def test_closing_an_access_does_not_notify_again(
    doctor: DoctorProfile, patient: PatientProfile
) -> None:
    """Only the opening of an access is notified."""
    access = open_access(doctor, patient)

    close_emergency_access(doctor.user, access)

    assert Notification.objects.count() == 1
    assert Notification.objects.get().status == Notification.Status.PENDING


def test_notice_is_stamped_when_sent(doctor: DoctorProfile, patient: PatientProfile) -> None:
    """The sent timestamp is in the past and recorded once."""
    open_access(doctor, patient)
    deliver_pending()

    notification = Notification.objects.get()
    assert notification.sent_at <= timezone.now()
