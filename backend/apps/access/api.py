"""Patient-facing share endpoints.

Every view is restricted to the patient role and scoped to the caller's own
grants. The raw code is returned only by the creation call.
"""

from __future__ import annotations

from datetime import timedelta

from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.access.models import ShareGrant
from apps.access.serializers import ShareGrantCreateSerializer, ShareGrantSerializer
from apps.access.services import create_share_grant, revoke_share_grant
from apps.accounts.permissions import IsPatient
from apps.audit.api import record_access
from apps.patients.services import get_or_create_profile

TARGET_TYPE = "share_grant"

ACTION_LIST = "patient.share.list"
ACTION_DENIED = "patient.share.denied"


class PatientShareListCreateView(APIView):
    """List and create the shares of the authenticated patient."""

    permission_classes = [IsPatient]

    def get(self, request: Request) -> Response:
        """Return the caller's shares, code excluded."""
        record_access(request.user, ACTION_LIST, target_type=TARGET_TYPE)

        grants = ShareGrant.objects.filter(patient__user=request.user)
        return Response(ShareGrantSerializer(grants, many=True).data)

    def post(self, request: Request) -> Response:
        """Create a share and reveal its code once."""
        serializer = ShareGrantCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        profile = get_or_create_profile(request.user)
        grant, raw_code = create_share_grant(
            profile,
            scope=serializer.validated_data["scope"],
            ttl=timedelta(minutes=serializer.validated_data["ttl_minutes"]),
        )
        return Response(
            {"grant": ShareGrantSerializer(grant).data, "code": raw_code},
            status=status.HTTP_201_CREATED,
        )


class PatientShareRevokeView(APIView):
    """Revoke one of the caller's shares."""

    permission_classes = [IsPatient]

    def post(self, request: Request, pk: int) -> Response:
        """Revoke the share, immediately and for good."""
        try:
            grant = get_object_or_404(ShareGrant, patient__user=request.user, pk=pk)
        except Http404:
            record_access(
                request.user,
                ACTION_DENIED,
                target_type=TARGET_TYPE,
                target_id=str(pk),
            )
            raise

        revoked = revoke_share_grant(request.user, grant)
        return Response(ShareGrantSerializer(revoked).data)
