"""Serializers for encrypted patient documents."""

from __future__ import annotations

from rest_framework import serializers

from apps.documents.models import Document
from apps.documents.services import read_metadata


class DocumentUploadSerializer(serializers.Serializer):
    """Validate a multipart upload; the real type is checked later."""

    file = serializers.FileField()


class DocumentReadSerializer(serializers.ModelSerializer):
    """Expose display metadata, never the ciphertext or the key."""

    name = serializers.SerializerMethodField()
    mime = serializers.SerializerMethodField()

    class Meta:
        model = Document
        fields = ("uid", "name", "mime", "size", "created_at")
        read_only_fields = fields

    def get_name(self, document: Document) -> str:
        """Decrypt the stored display name."""
        return read_metadata(document)["name"]

    def get_mime(self, document: Document) -> str:
        """Decrypt the stored MIME type."""
        return read_metadata(document)["mime"]
