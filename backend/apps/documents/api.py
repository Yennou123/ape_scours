"""Patient document endpoints (PAT-04).

Documents are always encrypted at rest, excluded from the emergency sheet,
and reachable only by their owner. Every operation is journalled, and the
download is journalled *before* decryption: if the audit write fails, no
byte leaves the server.
"""

from __future__ import annotations

from urllib.parse import quote

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext_lazy as _
from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.permissions import IsPatient
from apps.audit.api import record_access
from apps.documents.models import Document
from apps.documents.serializers import (
    DocumentReadSerializer,
    DocumentUploadSerializer,
)
from apps.documents.services import (
    DocumentError,
    read_content,
    read_metadata,
    store_document,
)
from apps.patients.services import get_or_create_profile

TARGET_TYPE = "document"

ACTION_LIST = "patient.document.list"
ACTION_CREATE = "patient.document.create"
ACTION_DOWNLOAD = "patient.document.download"
ACTION_DELETE = "patient.document.delete"


class PatientDocumentListCreateView(APIView):
    """List and upload the documents of the authenticated patient."""

    permission_classes = [IsPatient]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "document_upload"

    def get_throttles(self):
        """Rate-limit uploads only: listing stays responsive."""
        if self.request.method != "POST":
            return []
        return super().get_throttles()

    def get(self, request: Request) -> Response:
        """Return the caller's documents, metadata only."""
        record_access(request.user, ACTION_LIST, target_type=TARGET_TYPE)

        profile = get_or_create_profile(request.user)
        documents = Document.objects.filter(patient=profile)
        return Response(DocumentReadSerializer(documents, many=True).data)

    def post(self, request: Request) -> Response:
        """Validate, encrypt and store one uploaded document."""
        serializer = DocumentUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        record_access(request.user, ACTION_CREATE, target_type=TARGET_TYPE)

        profile = get_or_create_profile(request.user)
        try:
            document = store_document(profile, serializer.validated_data["file"])
        except DocumentError as exc:
            raise DRFValidationError(
                {"file": _("Unsupported, empty or too large document.")}
            ) from exc

        return Response(
            DocumentReadSerializer(document).data,
            status=status.HTTP_201_CREATED,
        )


class PatientDocumentDetailView(APIView):
    """Download or delete one of the caller's documents."""

    permission_classes = [IsPatient]

    def get(self, request: Request, uid) -> HttpResponse:
        """Journal the access, then stream the decrypted file."""
        document = get_object_or_404(
            Document,
            patient__user=request.user,
            uid=uid,
        )
        record_access(
            request.user,
            ACTION_DOWNLOAD,
            target_type=TARGET_TYPE,
            target_id=str(document.uid),
        )

        metadata = read_metadata(document)
        response = HttpResponse(
            read_content(document),
            content_type=metadata["mime"],
        )
        response["Content-Disposition"] = (
            f"attachment; filename*=UTF-8''{quote(metadata['name'], safe='')}"
        )
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "no-store"
        return response

    def delete(self, request: Request, uid) -> Response:
        """Delete one of the caller's documents for good."""
        document = get_object_or_404(
            Document,
            patient__user=request.user,
            uid=uid,
        )
        record_access(
            request.user,
            ACTION_DELETE,
            target_type=TARGET_TYPE,
            target_id=str(document.uid),
        )
        document.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
