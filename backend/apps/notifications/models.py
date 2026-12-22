"""Transactional notification outbox.

A notice is written in the same transaction as the event it reports, then
delivered later by ``manage.py send_notifications``. The emergency path never
waits for an SMTP round-trip, and a mail outage never loses the notice.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class Notification(models.Model):
    """One pending or delivered notice for one recipient.

    A notice targets either an account (``recipient``) or one encrypted
    emergency contact entry (``contact_entry``). Contact notices never store
    the phone number: it is decrypted only when the worker delivers them.

    ``context`` holds display values only (hospital, reason code, timestamp):
    never a medical payload, never a file, never a password.
    """

    class Channel(models.TextChoices):
        """How a notice is delivered."""

        EMAIL = "email", _("Email")
        SMS = "sms", _("SMS")

    class Kind(models.TextChoices):
        """Events that notify a patient."""

        EMERGENCY_ACCESS = "emergency_access", _("Emergency access")
        EMERGENCY_CONTACT = "emergency_contact", _("Emergency contact alert")
        DELETION_DECIDED = "deletion_decided", _("Account deletion decided")

    class Status(models.TextChoices):
        """Delivery state of a notice."""

        PENDING = "pending", _("Pending")
        SENT = "sent", _("Sent")
        FAILED = "failed", _("Failed")

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
        verbose_name=_("recipient"),
        null=True,
        blank=True,
    )
    contact_entry = models.ForeignKey(
        "patients.MedicalEntry",
        on_delete=models.CASCADE,
        related_name="contact_notifications",
        verbose_name=_("contact entry"),
        null=True,
        blank=True,
    )
    channel = models.CharField(
        _("channel"),
        max_length=8,
        choices=Channel.choices,
        default=Channel.EMAIL,
    )
    kind = models.CharField(_("kind"), max_length=40, choices=Kind.choices)
    context = models.JSONField(_("context"), default=dict, blank=True)
    status = models.CharField(
        _("status"),
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    attempts = models.PositiveSmallIntegerField(_("attempts"), default=0)
    last_error = models.CharField(_("last error"), max_length=64, blank=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    sent_at = models.DateTimeField(_("sent at"), null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = _("notification")
        verbose_name_plural = _("notifications")
        indexes = [
            models.Index(
                fields=["status", "created_at"],
                name="notifications_status_idx",
            ),
        ]

    def __str__(self) -> str:
        """Return a neutral identification, never the recipient address."""
        return f"notification #{self.pk} ({self.kind}, {self.channel}, {self.status})"
