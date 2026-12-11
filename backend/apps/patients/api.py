"""Patient-facing endpoints.

Every view is restricted to the patient role and scoped to the caller's own
profile: there is no way to read or write another patient's entries, and no
patient listing exists.

Each access is journalised before any medical data is returned.
"""

from __future__ import annotations

from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsPatient
from apps.audit.api import record_access
from apps.patients.models import MedicalEntry
from apps.patients.serializers import (
    EmergencyCardSerializer,
    MedicalEntryReadSerializer,
    MedicalEntryWriteSerializer,
)
from apps.patients.services import (
    add_entry,
    get_or_create_card,
    get_or_create_profile,
    regenerate_card,
    update_entry,
)

TARGET_TYPE = "medical_entry"

ACTION_LIST = "patient.entry.list"
ACTION_CREATE = "patient.entry.create"
ACTION_READ = "patient.entry.read"
ACTION_UPDATE = "patient.entry.update"
ACTION_DELETE = "patient.entry.delete"
ACTION_DENIED = "patient.entry.denied"
ACTION_CARD_READ = "patient.card.read"


class PatientEntryListCreateView(APIView):
    """List and create entries of the authenticated patient."""

    permission_classes = [IsPatient]

    def get(self, request: Request) -> Response:
        """Return the caller's entries, once the access is journalised."""
        record_access(request.user, ACTION_LIST, target_type=TARGET_TYPE)

        profile = get_or_create_profile(request.user)
        entries = MedicalEntry.objects.filter(patient=profile)
        return Response(MedicalEntryReadSerializer(entries, many=True).data)

    def post(self, request: Request) -> Response:
        """Encrypt and store a new entry for the caller."""
        serializer = MedicalEntryWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        record_access(request.user, ACTION_CREATE, target_type=TARGET_TYPE)

        profile = get_or_create_profile(request.user)
        entry = add_entry(
            profile,
            serializer.validated_data["entry_type"],
            serializer.validated_data["payload"],
            include_in_emergency=serializer.validated_data["include_in_emergency"],
        )
        return Response(
            MedicalEntryReadSerializer(entry).data,
            status=status.HTTP_201_CREATED,
        )


class PatientEntryDetailView(APIView):
    """Read, update or delete one of the caller's entries."""

    permission_classes = [IsPatient]

    def get(self, request: Request, uid) -> Response:
        """Return one entry owned by the caller."""
        entry = self._get_own_entry(request, uid)
        record_access(request.user, ACTION_READ, target_type=TARGET_TYPE, target_id=str(entry.uid))
        return Response(MedicalEntryReadSerializer(entry).data)

    def patch(self, request: Request, uid) -> Response:
        """Partially update one entry owned by the caller."""
        entry = self._get_own_entry(request, uid)
        serializer = MedicalEntryWriteSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        record_access(
            request.user, ACTION_UPDATE, target_type=TARGET_TYPE, target_id=str(entry.uid)
        )

        data = serializer.validated_data
        if "entry_type" in data:
            entry.entry_type = data["entry_type"]
        if "include_in_emergency" in data:
            entry.include_in_emergency = data["include_in_emergency"]

        if "payload" in data:
            update_entry(entry, data["payload"])
        else:
            entry.save()

        return Response(MedicalEntryReadSerializer(entry).data)

    def delete(self, request: Request, uid) -> Response:
        """Delete one entry owned by the caller."""
        entry = self._get_own_entry(request, uid)
        record_access(
            request.user, ACTION_DELETE, target_type=TARGET_TYPE, target_id=str(entry.uid)
        )
        entry.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @staticmethod
    def _get_own_entry(request: Request, uid) -> MedicalEntry:
        """Return the entry or a 404 when it belongs to someone else."""
        try:
            return get_object_or_404(MedicalEntry, patient__user=request.user, uid=uid)
        except Http404:
            record_access(request.user, ACTION_DENIED, target_type=TARGET_TYPE, target_id=str(uid))
            raise


class PatientEmergencyCardView(APIView):
    """Read or regenerate the caller's emergency card."""

    permission_classes = [IsPatient]

    def get(self, request: Request) -> Response:
        """Return the card, journalised before the token is displayed."""
        record_access(request.user, ACTION_CARD_READ, target_type="emergency_card")

        profile = get_or_create_profile(request.user)
        card = get_or_create_card(profile)
        return Response(EmergencyCardSerializer(card).data)

    def post(self, request: Request) -> Response:
        """Regenerate the card, invalidating the previous token."""
        profile = get_or_create_profile(request.user)
        card = regenerate_card(profile)
        return Response(EmergencyCardSerializer(card).data)
