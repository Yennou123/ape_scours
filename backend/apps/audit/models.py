"""Append-only, hash-chained audit log."""

from __future__ import annotations

from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

#: Previous hash of the first entry of the chain.
GENESIS_HASH = "0" * 64


class AuditLog(models.Model):
    """Immutable audit entry.

    Only insertions are allowed: ``save()`` refuses updates and ``delete()``
    always raises. On PostgreSQL, a database trigger also refuses every
    ``UPDATE`` and ``DELETE``, including bulk queries and raw SQL. Each entry
    stores the hash of its predecessor (``prev_hash``) and its own hash
    (``entry_hash``), so any alteration breaks
    :func:`apps.audit.services.verify_chain`.

    The actor is stored as a snapshot (``actor_id`` and ``actor_role``)
    instead of a foreign key: a cascade or a ``SET NULL`` would rewrite
    existing rows and break the chain.

    ``metadata`` must never contain medical data.
    """

    created_at = models.DateTimeField(_("created at"), default=timezone.now, editable=False)
    actor_id = models.IntegerField(_("actor id"), null=True, blank=True, editable=False)
    actor_role = models.CharField(_("actor role"), max_length=20, blank=True, editable=False)
    action = models.CharField(_("action"), max_length=64, db_index=True, editable=False)
    target_type = models.CharField(_("target type"), max_length=64, blank=True, editable=False)
    target_id = models.CharField(_("target id"), max_length=64, blank=True, editable=False)
    metadata = models.JSONField(_("metadata"), default=dict, blank=True, editable=False)
    prev_hash = models.CharField(_("previous hash"), max_length=64, unique=True, editable=False)
    entry_hash = models.CharField(_("entry hash"), max_length=64, unique=True, editable=False)

    class Meta:
        ordering = ("id",)
        verbose_name = _("audit entry")
        verbose_name_plural = _("audit entries")
        indexes = [
            models.Index(fields=["-created_at"], name="audit_created_desc_idx"),
            models.Index(fields=["actor_id", "created_at"], name="audit_actor_time_idx"),
        ]

    def __str__(self) -> str:
        """Return a short identification of the entry."""
        return f"{self.created_at.isoformat()} {self.action} {self.entry_hash[:12]}"

    def save(self, *args, **kwargs) -> None:
        """Insert the entry. Updating an existing entry is refused."""
        if not self._state.adding:
            raise ValueError("Audit entries are append-only: updates are forbidden.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs) -> None:
        """Refuse deletion: the audit log is append-only."""
        raise ValueError("Audit entries are append-only: deletion is forbidden.")
