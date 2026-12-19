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
from django.utils import timezone
from django.utils.translation import gettext

from apps.notifications.models import Notification

if TYPE_CHECKING:
    from apps.access.models import EmergencyAccess

logger = logging.getLogger(__name__)

#: Delivery attempts before a notice is given up.
MAX_SEND_ATTEMPTS = 5

#: Why a notice could not be delivered, without exposing the address.
ERROR_NO_ADDRESS = "no_address"
ERROR_TRANSPORT = "transport_error"


def queue_emergency_access_notification(access: EmergencyAccess) -> Notification:
    """Queue the patient's notice for one break-glass access.

    Called inside the access transaction: the notice exists if and only if
    the access exists. Only display values are stored, never medical content.
    """
    return Notification.objects.create(
        recipient=access.patient.user,
        kind=Notification.Kind.EMERGENCY_ACCESS,
        context={
            "hospital": access.doctor.hospital.name,
            "reason": access.reason,
            "started_at": access.started_at.isoformat(),
        },
    )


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
        .select_related("recipient")
        .order_by("created_at", "id")[:limit]
    )

    for notification in pending:
        notification.attempts += 1
        address = (notification.recipient.email or "").strip()
        if not address:
            _mark_failed(notification, ERROR_NO_ADDRESS)
            stats["failed"] += 1
            continue

        subject, body = render(notification)
        try:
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
