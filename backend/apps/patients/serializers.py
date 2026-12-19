"""Serializers for patient medical entries.

Writes take a plaintext JSON object; reads decrypt through the service
layer. The stored ciphertext is never exposed.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework import serializers

from apps.patients.models import MedicalEntry
from apps.patients.services import read_entry


class MedicalEntryWriteSerializer(serializers.Serializer):
    """Validate an incoming entry before encryption."""

    entry_type = serializers.ChoiceField(choices=MedicalEntry.EntryType.choices)
    payload = serializers.JSONField()
    include_in_emergency = serializers.BooleanField(default=False)

    def validate_payload(self, value: Any) -> dict[str, Any]:
        """Accept JSON objects only."""
        if not isinstance(value, dict):
            raise serializers.ValidationError(_("The payload must be a JSON object."))
        return value


class MedicalEntryReadSerializer(serializers.Serializer):
    """Expose an entry, decrypting its payload for the caller."""

    uid = serializers.UUIDField(read_only=True)
    entry_type = serializers.CharField(read_only=True)
    payload = serializers.SerializerMethodField()
    include_in_emergency = serializers.BooleanField(read_only=True)
    validation_status = serializers.CharField(read_only=True)
    validated_by_name = serializers.CharField(read_only=True)
    validated_hospital_name = serializers.CharField(read_only=True)
    validated_at = serializers.DateTimeField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)

    def get_payload(self, entry: MedicalEntry) -> dict[str, Any]:
        """Return the decrypted payload."""
        return read_entry(entry)


class EmergencyCardSerializer(serializers.Serializer):
    """Expose the opaque card identifier."""

    token = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class SecretCodeSetSerializer(serializers.Serializer):
    """Validate the definition of the file secret code."""

    code = serializers.CharField(write_only=True, trim_whitespace=True)
    current_code = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        default="",
    )


class SecretCodeVerifySerializer(serializers.Serializer):
    """Validate a secret code submission."""

    code = serializers.CharField(write_only=True, trim_whitespace=True)
