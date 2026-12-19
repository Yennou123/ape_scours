"""Portable JSON export of one patient's record (PAT-05).

The export is a copy for the patient only: it decrypts entries and document
names on demand, and never includes credentials, hashes, wrapped keys, card
tokens or document contents.
"""

from __future__ import annotations

from typing import Any

from django.utils import timezone

from apps.patients.models import MedicalEntry
from apps.patients.services import read_entry


def _iso(value) -> str | None:
    """Render an optional timestamp in ISO format."""
    return value.isoformat() if value else None


def _entry_rows(profile) -> list[dict[str, Any]]:
    """Return the patient's medical entries, decrypted."""
    return [
        {
            "uid": str(entry.uid),
            "entry_type": entry.entry_type,
            "payload": read_entry(entry),
            "include_in_emergency": entry.include_in_emergency,
            "validation_status": entry.validation_status,
            "validated_by_name": entry.validated_by_name or None,
            "validated_hospital_name": entry.validated_hospital_name or None,
            "validated_at": _iso(entry.validated_at),
            "created_at": _iso(entry.created_at),
            "updated_at": _iso(entry.updated_at),
        }
        for entry in MedicalEntry.objects.filter(patient=profile)
    ]


def _document_rows(profile) -> list[dict[str, Any]]:
    """Return document metadata only, never the file contents."""
    from apps.documents.models import Document  # local: keep app layers apart
    from apps.documents.services import read_metadata

    rows = []
    for document in Document.objects.filter(patient=profile):
        metadata = read_metadata(document)
        rows.append(
            {
                "uid": str(document.uid),
                "name": metadata["name"],
                "mime": metadata["mime"],
                "size": document.size,
                "created_at": _iso(document.created_at),
            }
        )
    return rows


def _share_rows(profile) -> list[dict[str, Any]]:
    """Return the patient's shares, without their hashed code."""
    from apps.access.models import ShareGrant  # local: keep app layers apart

    grants = ShareGrant.objects.filter(patient=profile).select_related(
        "doctor__user", "doctor__hospital"
    )
    return [
        {
            "id": grant.pk,
            "scope": grant.scope,
            "created_at": _iso(grant.created_at),
            "expires_at": _iso(grant.expires_at),
            "redeemed_at": _iso(grant.redeemed_at),
            "revoked_at": _iso(grant.revoked_at),
            "doctor_username": (grant.doctor.user.get_username() if grant.doctor else None),
            "hospital": grant.doctor.hospital.name if grant.doctor else None,
        }
        for grant in grants
    ]


def _emergency_rows(profile) -> list[dict[str, Any]]:
    """Return emergency accesses that concerned the patient."""
    from apps.access.models import EmergencyAccess  # local: keep app layers apart

    accesses = EmergencyAccess.objects.filter(patient=profile).select_related(
        "doctor__user", "doctor__hospital"
    )
    return [
        {
            "id": access.pk,
            "reason": access.reason,
            "comment": access.comment,
            "started_at": _iso(access.started_at),
            "expires_at": _iso(access.expires_at),
            "ended_at": _iso(access.ended_at),
            "doctor_username": access.doctor.user.get_username(),
            "hospital": access.doctor.hospital.name,
        }
        for access in accesses
    ]


def export_patient_data(profile) -> dict[str, Any]:
    """Build the full portable export of one patient's record."""
    user = profile.user
    return {
        "format": "ape-scours.export/v1",
        "exported_at": timezone.now().isoformat(),
        "account": {
            "username": user.get_username(),
            "email": user.email,
            "role": user.role,
            "date_joined": _iso(user.date_joined),
        },
        "profile": {
            "created_at": _iso(profile.created_at),
        },
        "entries": _entry_rows(profile),
        "documents": _document_rows(profile),
        "shares": _share_rows(profile),
        "emergency_accesses": _emergency_rows(profile),
    }
