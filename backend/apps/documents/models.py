"""Encrypted patient documents.

A document is stored as two ciphertexts: its bytes and a small JSON metadata
blob (display name and MIME type). Neither the name nor the content is ever
written in clear, and both are bound to the patient and the document with
associated data.
"""

from __future__ import annotations

import uuid

from django.db import models
from django.utils.translation import gettext_lazy as _


class Document(models.Model):
    """One encrypted document owned by exactly one patient."""

    uid = models.UUIDField(_("uid"), default=uuid.uuid4, unique=True, editable=False)
    patient = models.ForeignKey(
        "patients.PatientProfile",
        on_delete=models.CASCADE,
        related_name="documents",
        verbose_name=_("patient"),
    )
    ciphertext = models.TextField(_("encrypted content"), editable=False)
    metadata = models.TextField(_("encrypted metadata"), editable=False)
    size = models.PositiveBigIntegerField(_("size in bytes"))
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = _("document")
        verbose_name_plural = _("documents")
        indexes = [
            models.Index(
                fields=["patient", "created_at"],
                name="documents_patient_idx",
            ),
        ]

    def __str__(self) -> str:
        """Return a neutral identification, never the file name."""
        return f"document #{self.pk} of patient #{self.patient_id}"
