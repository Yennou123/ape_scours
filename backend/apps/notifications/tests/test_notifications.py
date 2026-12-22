"""Tests for emergency access notifications (PAT-09)."""

from __future__ import annotations

import re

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
    render_sms,
)
from apps.notifications.sms import MAX_BODY_LENGTH as SMS_MAX_BODY_LENGTH
from apps.notifications.sms import SmsDeliveryError
from apps.patients import phone as patient_phone
from apps.patients.models import PatientProfile
from apps.patients.services import get_or_create_profile
from django.core import mail
from django.core.management import call_command
from django.utils import timezone, translation

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
PATIENT_EMAIL = "fictitious-notified@example.test"
SMS_EMAIL = "fictitious-sms-notified@example.test"
PHONE = "+212612345678"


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


@pytest.fixture
def sms_patient(monkeypatch) -> PatientProfile:
    """Return a patient with a verified phone and SMS notifications enabled."""
    user = User.objects.create_user(
        username="fictitious-sms-notification-patient",
        email=SMS_EMAIL,
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    profile = get_or_create_profile(user)
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        patient_phone,
        "send_sms",
        lambda to, body: sent.append((to, body)),
    )
    patient_phone.request_verification_code(profile, "0612345678")
    match = re.search(r"\b(\d{6})\b", sent[0][1])
    assert match is not None
    patient_phone.verify_phone(profile, match.group(1))
    patient_phone.set_sms_notifications(profile, True)
    profile.refresh_from_db()
    return profile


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
    assert notification.channel == Notification.Channel.EMAIL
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


def test_emergency_access_with_sms_consent_queues_email_and_sms(
    doctor: DoctorProfile, sms_patient: PatientProfile, monkeypatch
) -> None:
    """A verified, opted-in patient gets both email and SMS notices."""
    access = open_access(doctor, sms_patient)

    notifications = list(Notification.objects.order_by("id"))
    assert [notification.channel for notification in notifications] == [
        Notification.Channel.EMAIL,
        Notification.Channel.SMS,
    ]
    expected_context = {
        "hospital": "Fictitious Notification Hospital",
        "reason": EmergencyAccess.Reason.UNCONSCIOUS,
        "started_at": access.started_at.isoformat(),
    }
    for notification in notifications:
        assert notification.recipient == sms_patient.user
        assert notification.kind == Notification.Kind.EMERGENCY_ACCESS
        assert notification.status == Notification.Status.PENDING
        assert notification.context == expected_context
        stored = str(notification.context)
        assert "612345678" not in stored
        assert "+212" not in stored
        assert "fictitious justification" not in stored

    sms_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "apps.notifications.services.send_sms",
        lambda to, body: sms_calls.append((to, body)),
    )

    assert deliver_pending() == {"sent": 2, "failed": 0, "pending": 0}
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == [SMS_EMAIL]
    assert len(sms_calls) == 1
    assert sms_calls[0][0] == PHONE
    assert "Fictitious Notification Hospital" in sms_calls[0][1]
    assert "fictitious justification" not in sms_calls[0][1]
    assert PHONE not in sms_calls[0][1]
    assert len(sms_calls[0][1]) <= SMS_MAX_BODY_LENGTH
    assert Notification.objects.filter(status=Notification.Status.SENT).count() == 2


def test_sms_is_not_queued_when_notifications_are_disabled(
    doctor: DoctorProfile, sms_patient: PatientProfile
) -> None:
    """Turning SMS off removes it from later emergency notices."""
    patient_phone.set_sms_notifications(sms_patient, False)

    open_access(doctor, sms_patient)

    assert list(Notification.objects.values_list("channel", flat=True)) == [
        Notification.Channel.EMAIL
    ]


def test_sms_is_not_queued_for_an_unverified_phone(doctor: DoctorProfile) -> None:
    """An unverified number never triggers an SMS notice."""
    user = User.objects.create_user(
        username="fictitious-unverified-sms-patient",
        email=SMS_EMAIL,
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    profile = PatientProfile.objects.create(
        user=user,
        wrapped_data_key="v1:fictitious",
        encrypted_phone="v1:fictitious",
        sms_notifications_enabled=True,
        phone_verified_at=None,
    )

    open_access(doctor, profile)

    assert list(Notification.objects.values_list("channel", flat=True)) == [
        Notification.Channel.EMAIL
    ]


def test_sms_respects_later_opt_out_at_delivery(
    doctor: DoctorProfile, sms_patient: PatientProfile, monkeypatch
) -> None:
    """Disabling SMS after queueing prevents the send; the email still goes."""
    open_access(doctor, sms_patient)
    patient_phone.set_sms_notifications(sms_patient, False)
    sms_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "apps.notifications.services.send_sms",
        lambda to, body: sms_calls.append((to, body)),
    )

    assert deliver_pending() == {"sent": 1, "failed": 1, "pending": 0}

    sms_notice = Notification.objects.get(channel=Notification.Channel.SMS)
    assert sms_notice.status == Notification.Status.FAILED
    assert sms_notice.last_error == ERROR_NO_ADDRESS
    assert not sms_calls
    email_notice = Notification.objects.get(channel=Notification.Channel.EMAIL)
    assert email_notice.status == Notification.Status.SENT
    assert len(mail.outbox) == 1


def test_sms_transport_failure_is_retried_then_given_up(
    doctor: DoctorProfile,
    sms_patient: PatientProfile,
    monkeypatch,
    caplog,
) -> None:
    """An SMS outage retries only the SMS and never logs the phone number."""

    def refuse(to: str, body: str) -> None:
        raise SmsDeliveryError("fictitious SMS outage")

    monkeypatch.setattr("apps.notifications.services.send_sms", refuse)
    open_access(doctor, sms_patient)

    with caplog.at_level("WARNING"):
        first = deliver_pending()
    assert first == {"sent": 1, "failed": 0, "pending": 1}
    sms_notice = Notification.objects.get(channel=Notification.Channel.SMS)
    assert sms_notice.status == Notification.Status.PENDING
    assert sms_notice.attempts == 1
    assert sms_notice.last_error == ERROR_TRANSPORT
    email_notice = Notification.objects.get(channel=Notification.Channel.EMAIL)
    assert email_notice.status == Notification.Status.SENT
    assert "612345678" not in caplog.text
    assert "+212" not in caplog.text

    for _ in range(MAX_SEND_ATTEMPTS - 1):
        deliver_pending()

    sms_notice.refresh_from_db()
    assert sms_notice.status == Notification.Status.FAILED
    assert sms_notice.attempts == MAX_SEND_ATTEMPTS
    assert len(mail.outbox) == 1


def test_sms_body_is_bounded_for_long_display_values() -> None:
    """A very long hospital name is capped and the SMS stays provider-safe."""
    notification = Notification(
        kind=Notification.Kind.EMERGENCY_ACCESS,
        channel=Notification.Channel.SMS,
        context={
            "hospital": "Fictitious " + "H" * 300,
            "reason": EmergencyAccess.Reason.OTHER,
            "started_at": "2026-12-20T22:00:00+00:00",
        },
    )

    body = render_sms(notification)

    assert len(body) <= SMS_MAX_BODY_LENGTH
    assert "H" * 300 not in body
    assert "…" in body


def test_sms_renderer_refuses_unknown_kinds() -> None:
    """Only emergency notices render as SMS for now."""
    notification = Notification(
        kind=Notification.Kind.DELETION_DECIDED,
        channel=Notification.Channel.SMS,
        context={},
    )

    with pytest.raises(ValueError, match="Unsupported SMS"):
        render_sms(notification)


def add_contact(
    patient: PatientProfile,
    *,
    name: str = "Fictitious Contact",
    phone: str = "0698765432",
    notify_sms: bool = True,
    include_in_emergency: bool = True,
):
    """Store one structured emergency contact for the patient."""
    from apps.patients.models import MedicalEntry
    from apps.patients.services import add_entry

    return add_entry(
        patient,
        MedicalEntry.EntryType.EMERGENCY_CONTACT,
        {
            "name": name,
            "phone": phone,
            "relationship": "neighbour",
            "notify_sms": notify_sms,
        },
        include_in_emergency=include_in_emergency,
    )


def test_opted_in_contact_gets_one_sms_without_details(
    doctor: DoctorProfile, sms_patient: PatientProfile, monkeypatch, caplog
) -> None:
    """A structured, included, opted-in contact is alerted once."""
    entry = add_contact(sms_patient)

    open_access(doctor, sms_patient)

    contact_notices = Notification.objects.filter(kind=Notification.Kind.EMERGENCY_CONTACT)
    assert contact_notices.count() == 1
    notice = contact_notices.get()
    assert notice.channel == Notification.Channel.SMS
    assert notice.recipient is None
    assert notice.contact_entry == entry
    stored = str(notice.context)
    assert "698765432" not in stored
    assert "Fictitious Contact" not in stored
    assert "neighbour" not in stored

    sms_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "apps.notifications.services.send_sms",
        lambda to, body: sms_calls.append((to, body)),
    )

    with caplog.at_level("WARNING"):
        assert deliver_pending() == {"sent": 3, "failed": 0, "pending": 0}

    assert sorted(to for to, _ in sms_calls) == [PHONE, "+212698765432"]
    contact_body = next(body for to, body in sms_calls if to == "+212698765432")
    assert "Fictitious Notification Hospital" in contact_body
    assert "Fictitious Contact" not in contact_body
    assert "698765432" not in contact_body
    assert "fictitious justification" not in contact_body
    assert len(contact_body) <= SMS_MAX_BODY_LENGTH
    assert "698765432" not in caplog.text


def test_contact_without_sms_consent_is_not_notified(
    doctor: DoctorProfile, sms_patient: PatientProfile
) -> None:
    """A contact that did not opt in is never texted."""
    add_contact(sms_patient, notify_sms=False)

    open_access(doctor, sms_patient)

    assert not Notification.objects.filter(kind=Notification.Kind.EMERGENCY_CONTACT).exists()


def test_contact_excluded_from_the_sheet_is_not_notified(
    doctor: DoctorProfile, sms_patient: PatientProfile
) -> None:
    """A contact removed from the emergency sheet stays out of the alert."""
    add_contact(sms_patient, include_in_emergency=False)

    open_access(doctor, sms_patient)

    assert not Notification.objects.filter(kind=Notification.Kind.EMERGENCY_CONTACT).exists()


def test_legacy_contact_payload_is_not_notified(
    doctor: DoctorProfile, sms_patient: PatientProfile
) -> None:
    """A free-form legacy contact has no number to text."""
    from apps.patients import crypto
    from apps.patients.models import MedicalEntry
    from apps.patients.services import add_entry, build_entry_aad

    entry = add_entry(
        sms_patient,
        MedicalEntry.EntryType.EMERGENCY_CONTACT,
        {
            "name": "Fictitious Contact",
            "phone": "0698765432",
            "relationship": "",
            "notify_sms": True,
        },
        include_in_emergency=True,
    )
    entry.payload = crypto.encrypt_json(
        sms_patient.get_data_key(),
        {"note": "fictitious legacy contact"},
        aad=build_entry_aad(sms_patient, entry.uid),
    )
    entry.save(update_fields=["payload"])

    open_access(doctor, sms_patient)

    assert not Notification.objects.filter(kind=Notification.Kind.EMERGENCY_CONTACT).exists()


def test_unreadable_contact_is_skipped_without_leaking(
    doctor: DoctorProfile, sms_patient: PatientProfile, caplog
) -> None:
    """A corrupted contact ciphertext never blocks the access or logs data."""
    entry = add_contact(sms_patient)
    entry.payload = "v1:not-a-valid-ciphertext"
    entry.save(update_fields=["payload"])

    with caplog.at_level("WARNING"):
        access = open_access(doctor, sms_patient)

    assert access.pk is not None
    assert not Notification.objects.filter(kind=Notification.Kind.EMERGENCY_CONTACT).exists()
    assert "notification.contact_unreadable" in caplog.text
    assert "698765432" not in caplog.text


def test_contact_opt_out_before_delivery_prevents_the_sms(
    doctor: DoctorProfile, sms_patient: PatientProfile, monkeypatch
) -> None:
    """Withdrawing consent between queueing and sending stops the SMS."""
    from apps.patients.services import update_entry

    entry = add_contact(sms_patient)
    open_access(doctor, sms_patient)
    update_entry(
        entry,
        {
            "name": "Fictitious Contact",
            "phone": "0698765432",
            "relationship": "neighbour",
            "notify_sms": False,
        },
    )
    sms_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "apps.notifications.services.send_sms",
        lambda to, body: sms_calls.append((to, body)),
    )

    assert deliver_pending() == {"sent": 2, "failed": 1, "pending": 0}

    contact_notice = Notification.objects.get(kind=Notification.Kind.EMERGENCY_CONTACT)
    assert contact_notice.status == Notification.Status.FAILED
    assert contact_notice.last_error == ERROR_NO_ADDRESS
    assert [to for to, _ in sms_calls] == [PHONE]


def test_emergency_email_is_localized_in_arabic(
    doctor: DoctorProfile, patient: PatientProfile
) -> None:
    """An Arabic patient receives the emergency email in Arabic."""
    patient.user.language = User.Language.ARABIC
    patient.user.save(update_fields=["language"])
    open_access(doctor, patient)

    assert deliver_pending() == {"sent": 1, "failed": 0, "pending": 0}

    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.subject == "وصول طارئ إلى سجلك الطبي APE-scours"
    assert "تم فتح وصول طارئ" in message.body
    assert "Fictitious Notification Hospital" in message.body
    assert "المريض فاقد الوعي" in message.body
    assert "Emergency access" not in message.body


def test_sms_notices_follow_the_patient_language(
    doctor: DoctorProfile, sms_patient: PatientProfile, monkeypatch
) -> None:
    """Patient and contact SMS are rendered in the patient's language."""
    sms_patient.user.language = User.Language.ARABIC
    sms_patient.user.save(update_fields=["language"])
    add_contact(sms_patient)
    open_access(doctor, sms_patient)
    sms_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "apps.notifications.services.send_sms",
        lambda to, body: sms_calls.append((to, body)),
    )

    assert deliver_pending() == {"sent": 3, "failed": 0, "pending": 0}

    assert len(sms_calls) == 2
    for _, body in sms_calls:
        assert "APE-scours" in body
        assert "وصول طارئ" in body
        assert "Emergency access" not in body
        assert len(body) <= SMS_MAX_BODY_LENGTH
    contact_body = next(body for to, body in sms_calls if to == "+212698765432")
    assert "سجل شخص" in contact_body


def test_unknown_language_falls_back_to_french(
    doctor: DoctorProfile, patient: PatientProfile
) -> None:
    """A legacy or corrupted language value still renders a French notice."""
    User.objects.filter(pk=patient.user_id).update(language="de")
    patient.user.refresh_from_db()
    open_access(doctor, patient)

    assert deliver_pending() == {"sent": 1, "failed": 0, "pending": 0}

    message = mail.outbox[0]
    assert message.subject == "Accès d'urgence à votre dossier médical APE-scours"
    assert "Un accès d'urgence" in message.body


def test_deletion_decision_email_is_localized_in_arabic(patient: PatientProfile) -> None:
    """The deletion decision email follows the patient's language."""
    patient.user.language = User.Language.ARABIC
    patient.user.save(update_fields=["language"])
    Notification.objects.create(
        recipient=patient.user,
        kind=Notification.Kind.DELETION_DECIDED,
        context={"reference": "FICT-REF-1", "status": "approved"},
    )

    assert deliver_pending() == {"sent": 1, "failed": 0, "pending": 0}

    message = mail.outbox[0]
    assert message.subject == "تمت الموافقة على حذف حساب APE-scours"
    assert "FICT-REF-1" in message.body
    assert "تمت الموافقة على طلب حذف" in message.body


def test_reason_label_is_translated_under_an_override(doctor: DoctorProfile) -> None:
    """Reason labels stored as codes are rendered in the active language."""
    notification = Notification(
        kind=Notification.Kind.EMERGENCY_ACCESS,
        channel=Notification.Channel.EMAIL,
        context={
            "hospital": "Fictitious Notification Hospital",
            "reason": EmergencyAccess.Reason.UNCONSCIOUS,
            "started_at": "2026-12-20T22:00:00+00:00",
        },
    )

    with translation.override("ar"):
        _, body = render(notification)

    assert "المريض فاقد الوعي" in body
    assert "Patient unconscious" not in body
