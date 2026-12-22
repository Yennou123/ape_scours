"""Queue and deliver patient notifications (PAT-09).

Delivery is decoupled from the emergency path: the notice is queued inside
the access transaction, then a worker command sends it. Failures are retried
a bounded number of times and never block care.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone, translation
from django.utils.translation import gettext

from apps.accounts.language import language_for
from apps.notifications.models import Notification
from apps.notifications.sms import MAX_BODY_LENGTH as SMS_MAX_BODY_LENGTH
from apps.notifications.sms import send_sms

if TYPE_CHECKING:
    from apps.access.models import EmergencyAccess

logger = logging.getLogger(__name__)

#: Delivery attempts before a notice is given up.
MAX_SEND_ATTEMPTS = 5

#: Why a notice could not be delivered, without exposing the address.
ERROR_NO_ADDRESS = "no_address"
ERROR_TRANSPORT = "transport_error"

#: Maximum display lengths copied into one SMS notice.
SMS_FIELD_LIMIT = 80
SMS_DATE_LIMIT = 40


def _bounded(value: object, limit: int) -> str:
    """Collapse whitespace and cap a display value used in a notice."""
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def queue_emergency_access_notification(access: EmergencyAccess) -> list[Notification]:
    """Queue the patient's notices for one break-glass access.

    An email is always queued. An SMS is queued to the patient only when the
    phone number is verified and SMS notifications are explicitly enabled.
    Each structured emergency contact with ``notify_sms`` also gets an SMS.
    Called inside the access transaction: the notices exist if and only if
    the access exists. Only display values are stored, never medical content,
    the phone number or the contact details.
    """
    context = {
        "hospital": access.doctor.hospital.name,
        "reason": access.reason,
        "started_at": access.started_at.isoformat(),
    }
    notifications = [
        Notification.objects.create(
            recipient=access.patient.user,
            kind=Notification.Kind.EMERGENCY_ACCESS,
            channel=Notification.Channel.EMAIL,
            context=context,
        )
    ]
    patient = access.patient
    if (
        patient.encrypted_phone
        and patient.phone_verified_at is not None
        and patient.sms_notifications_enabled
    ):
        notifications.append(
            Notification.objects.create(
                recipient=patient.user,
                kind=Notification.Kind.EMERGENCY_ACCESS,
                channel=Notification.Channel.SMS,
                context=context,
            )
        )
    notifications.extend(_queue_emergency_contact_notifications(access, context))
    return notifications


def _queue_emergency_contact_notifications(
    access: EmergencyAccess,
    context: dict[str, str],
) -> list[Notification]:
    """Queue one SMS per structured emergency contact that opted in.

    Only contacts the patient keeps in the emergency sheet are notified: an
    excluded contact is not part of the emergency disclosure.
    """
    from apps.patients import crypto  # local: keep app layers apart
    from apps.patients.contacts import emergency_contact_from_payload
    from apps.patients.models import MedicalEntry
    from apps.patients.services import read_entry

    notifications: list[Notification] = []
    entries = MedicalEntry.objects.filter(
        patient=access.patient,
        entry_type=MedicalEntry.EntryType.EMERGENCY_CONTACT,
        include_in_emergency=True,
    )
    for entry in entries:
        try:
            contact = emergency_contact_from_payload(read_entry(entry))
        except crypto.EncryptionError:
            logger.warning("notification.contact_unreadable")
            continue
        if contact is None or not contact["notify_sms"]:
            continue
        notifications.append(
            Notification.objects.create(
                recipient=None,
                contact_entry=entry,
                kind=Notification.Kind.EMERGENCY_CONTACT,
                channel=Notification.Channel.SMS,
                context=context,
            )
        )
    return notifications


def queue_deletion_decision_notification(request_row) -> Notification:
    """Queue the patient's notice for a deletion decision.

    Called inside the decision transaction: the notice exists if and only if
    the decision exists. Only the opaque reference and status are stored.
    """
    return Notification.objects.create(
        recipient=request_row.user,
        kind=Notification.Kind.DELETION_DECIDED,
        context={
            "reference": request_row.reference,
            "status": request_row.status,
        },
    )


def _render_emergency_access(notification: Notification) -> tuple[str, str]:
    """Render the notice for one break-glass access."""
    from apps.access.models import EmergencyAccess  # local: keep app layers apart

    context = notification.context or {}
    reason = dict(EmergencyAccess.Reason.choices).get(context.get("reason", ""), "")
    subject = gettext("Emergency access to your APE-scours medical record")
    body = gettext(
        "An emergency access to your APE-scours record was opened on %(date)s "
        "at %(hospital)s. Declared reason: %(reason)s. Sign in to review your "
        "access journal. If you did not expect this access, contact the "
        "platform support."
    ) % {
        "date": context.get("started_at", ""),
        "hospital": context.get("hospital", ""),
        "reason": reason,
    }
    return subject, body


def _render_deletion_decision(notification: Notification) -> tuple[str, str]:
    """Render the notice for an account deletion decision."""
    context = notification.context or {}
    reference = context.get("reference", "")
    if context.get("status") == "approved":
        subject = gettext("APE-scours account deletion approved")
        body = gettext(
            "Your account deletion request %(reference)s was approved. An "
            "administrator will delete your account and your medical record. "
            "If you did not ask for this, contact the platform support."
        ) % {"reference": reference}
    else:
        subject = gettext("APE-scours account deletion refused")
        body = gettext(
            "Your account deletion request %(reference)s was refused. Your "
            "account and your medical record remain unchanged. Contact the "
            "platform support for details."
        ) % {"reference": reference}
    return subject, body


def render(notification: Notification) -> tuple[str, str]:
    """Return the localized subject and body of a notice."""
    if notification.kind == Notification.Kind.EMERGENCY_ACCESS:
        return _render_emergency_access(notification)
    if notification.kind == Notification.Kind.DELETION_DECIDED:
        return _render_deletion_decision(notification)
    raise ValueError("Unknown notification kind.")


def render_sms(notification: Notification) -> str:
    """Render a bounded SMS body from display values only."""
    from apps.access.models import EmergencyAccess  # local: keep app layers apart

    context = notification.context or {}
    reason = dict(EmergencyAccess.Reason.choices).get(context.get("reason", ""), "")
    values = {
        "hospital": _bounded(context.get("hospital", ""), SMS_FIELD_LIMIT),
        "date": _bounded(context.get("started_at", ""), SMS_DATE_LIMIT),
        "reason": _bounded(reason, SMS_FIELD_LIMIT),
    }
    if notification.kind == Notification.Kind.EMERGENCY_ACCESS:
        body = (
            gettext(
                "APE-scours: emergency access to your record at %(hospital)s "
                "(%(date)s). Reason: %(reason)s. Check your access journal."
            )
            % values
        )
    elif notification.kind == Notification.Kind.EMERGENCY_CONTACT:
        body = (
            gettext(
                "APE-scours: emergency access to the record of a person you are "
                "listed as an emergency contact for at %(hospital)s (%(date)s). "
                "Reason: %(reason)s."
            )
            % values
        )
    else:
        raise ValueError("Unsupported SMS notification kind.")
    if len(body) > SMS_MAX_BODY_LENGTH:
        return body[: SMS_MAX_BODY_LENGTH - 1].rstrip() + "…"
    return body


def _delivery_address(notification: Notification) -> str:
    """Resolve a delivery address without ever logging or storing it.

    For a contact notice, the encrypted entry is decrypted at delivery time
    and only a current ``notify_sms`` contact is used. For a patient SMS, the
    current consent state and encrypted number are read at delivery time. A
    missing, unverified, disabled, unreadable or legacy target returns an
    empty address so the notice fails without trying a provider.
    """
    if notification.contact_entry_id is not None:
        from apps.patients import crypto  # local: keep app layers apart
        from apps.patients.contacts import emergency_contact_from_payload
        from apps.patients.services import read_entry

        try:
            contact = emergency_contact_from_payload(read_entry(notification.contact_entry))
        except crypto.EncryptionError:
            logger.warning("notification.contact_unreadable")
            return ""
        if contact is None or not contact["notify_sms"]:
            return ""
        return contact["phone"]

    if notification.channel != Notification.Channel.SMS:
        if notification.recipient is None:
            return ""
        return (notification.recipient.email or "").strip()

    from apps.patients.models import PatientProfile  # local: keep app layers apart
    from apps.patients.phone import PhoneVerificationError, decrypt_phone

    profile = PatientProfile.objects.filter(user_id=notification.recipient_id).first()
    if (
        profile is None
        or not profile.encrypted_phone
        or profile.phone_verified_at is None
        or not profile.sms_notifications_enabled
    ):
        return ""
    try:
        return decrypt_phone(profile)
    except PhoneVerificationError:
        logger.warning("notification.sms_address_unreadable")
        return ""


def _notification_language(notification: Notification) -> str:
    """Return the recipient's language for rendering one notice."""
    if notification.contact_entry_id is not None:
        return language_for(notification.contact_entry.patient.user)
    if notification.recipient is not None:
        return language_for(notification.recipient)
    return "fr"


def _mark_failed(notification: Notification, error: str) -> None:
    """Store a final failure, without any transport detail."""
    notification.status = Notification.Status.FAILED
    notification.last_error = error
    notification.save(update_fields=["status", "attempts", "last_error"])


def deliver_pending(limit: int = 100) -> dict[str, int]:
    """Send pending notices, at most ``limit`` per run.

    Returns counters suitable for the management command output.
    """
    stats = {"sent": 0, "failed": 0, "pending": 0}
    pending = (
        Notification.objects.filter(
            status=Notification.Status.PENDING,
            attempts__lt=MAX_SEND_ATTEMPTS,
        )
        .select_related("recipient", "contact_entry__patient__user")
        .order_by("created_at", "id")[:limit]
    )

    for notification in pending:
        notification.attempts += 1
        address = _delivery_address(notification)
        if not address:
            _mark_failed(notification, ERROR_NO_ADDRESS)
            stats["failed"] += 1
            continue

        try:
            with translation.override(_notification_language(notification)):
                if notification.channel == Notification.Channel.SMS:
                    send_sms(address, render_sms(notification))
                else:
                    subject, body = render(notification)
                    send_mail(
                        subject,
                        body,
                        settings.DEFAULT_FROM_EMAIL,
                        [address],
                        fail_silently=False,
                    )
        except Exception:  # noqa: BLE001 - the notice must never crash the worker
            logger.warning("notification.delivery_failed")
            notification.last_error = ERROR_TRANSPORT
            if notification.attempts >= MAX_SEND_ATTEMPTS:
                _mark_failed(notification, ERROR_TRANSPORT)
                stats["failed"] += 1
            else:
                notification.save(update_fields=["attempts", "last_error"])
                stats["pending"] += 1
            continue

        notification.status = Notification.Status.SENT
        notification.sent_at = timezone.now()
        notification.last_error = ""
        notification.save(update_fields=["status", "sent_at", "attempts", "last_error"])
        stats["sent"] += 1

    return stats
