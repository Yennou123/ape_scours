"""Share and emergency access endpoints.

Patient scope: manage their own shares and card.

Doctor scope: redeem a code, open a break-glass access, read the medical file
only while an authorisation is active. Every read is journalised *before* any
payload is decrypted.
"""

from __future__ import annotations

from datetime import timedelta

from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.access.models import EmergencyAccess, ShareGrant
from apps.access.serializers import (
    EmergencyAccessCreateSerializer,
    JournalEntrySerializer,
    ShareGrantCreateSerializer,
    ShareGrantSerializer,
    ShareRedeemSerializer,
)
from apps.access.services import (
    EmergencyAccessError,
    ShareError,
    close_emergency_access,
    create_emergency_access,
    create_share_grant,
    redeem_share_grant,
    revoke_share_grant,
)
from apps.accounts.permissions import IsDoctor, IsPatient
from apps.audit.api import record_access
from apps.audit.models import AuditLog
from apps.hospitals.models import DoctorProfile
from apps.patients.models import EmergencyCard, MedicalEntry
from apps.patients.serializers import MedicalEntryReadSerializer, MedicalEntryWriteSerializer
from apps.patients.services import add_validated_entry, get_or_create_profile

TARGET_TYPE = "share_grant"

ACTION_LIST = "patient.share.list"
ACTION_DENIED = "patient.share.denied"

ACTION_DOCTOR_READ_SHARE = "doctor.share.read"
ACTION_DOCTOR_CREATE_SHARE = "doctor.entry.create"
ACTION_DOCTOR_READ_EMERGENCY = "doctor.emergency.read"
ACTION_DOCTOR_DENIED = "doctor.access.denied"


def active_doctor_profile(user) -> DoctorProfile:
    """Return the doctor profile, provided their hospital is active."""
    profile = DoctorProfile.objects.select_related("hospital").filter(user=user).first()
    if profile is None or not profile.hospital.is_active:
        raise PermissionDenied(_("No active hospital is attached to this account."))
    return profile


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


class DoctorShareRedeemView(APIView):
    """Doctor: redeem a share code presented by a patient."""

    permission_classes = [IsDoctor]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "share_redeem"

    def post(self, request: Request) -> Response:
        """Bind the share to the caller or report a generic refusal."""
        doctor = active_doctor_profile(request.user)
        serializer = ShareRedeemSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            grant = redeem_share_grant(serializer.validated_data["code"], doctor)
        except ShareError as exc:
            raise DRFValidationError({"detail": _("Invalid or expired share code.")}) from exc

        return Response(
            {
                "patient": grant.patient_id,
                "scope": grant.scope,
                "expires_at": grant.expires_at,
                "allows_write": grant.allows_write,
            }
        )


class DoctorPatientEntriesView(APIView):
    """Doctor: read a patient file while an authorisation is active.

    A share exposes the whole file until it expires or is revoked. An emergency
    access exposes the emergency sheet only, read-only.
    """

    permission_classes = [IsDoctor]

    def get(self, request: Request, patient_id: int) -> Response:
        """Return the authorised entries, after journalising the access."""
        doctor = active_doctor_profile(request.user)
        now = timezone.now()

        emergency = EmergencyAccess.objects.filter(
            doctor=doctor,
            patient_id=patient_id,
            ended_at__isnull=True,
            expires_at__gt=now,
        ).first()

        if emergency is not None:
            record_access(
                request.user,
                ACTION_DOCTOR_READ_EMERGENCY,
                target_type="patient",
                target_id=str(patient_id),
            )
            entries = MedicalEntry.objects.filter(
                patient_id=patient_id,
                include_in_emergency=True,
            )
            return Response(MedicalEntryReadSerializer(entries, many=True).data)

        share = ShareGrant.objects.filter(
            patient_id=patient_id,
            doctor=doctor,
            revoked_at__isnull=True,
            expires_at__gt=now,
        ).first()

        if share is None:
            record_access(
                request.user,
                ACTION_DOCTOR_DENIED,
                target_type="patient",
                target_id=str(patient_id),
            )
            raise Http404(_("No active authorisation for this patient."))

        record_access(
            request.user,
            ACTION_DOCTOR_READ_SHARE,
            target_type=TARGET_TYPE,
            target_id=str(share.pk),
        )
        entries = MedicalEntry.objects.filter(patient_id=patient_id)
        return Response(MedicalEntryReadSerializer(entries, many=True).data)

    def post(self, request: Request, patient_id: int) -> Response:
        """Add an entry validated by the doctor, during a read-write share only."""
        doctor = active_doctor_profile(request.user)
        now = timezone.now()
        share = ShareGrant.objects.filter(
            patient_id=patient_id,
            doctor=doctor,
            scope=ShareGrant.Scope.READ_WRITE,
            revoked_at__isnull=True,
            expires_at__gt=now,
        ).first()
        if share is None:
            record_access(
                request.user,
                ACTION_DOCTOR_DENIED,
                target_type="patient",
                target_id=str(patient_id),
            )
            raise Http404(_("No active write authorisation for this patient."))

        serializer = MedicalEntryWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        record_access(
            request.user,
            ACTION_DOCTOR_CREATE_SHARE,
            target_type=TARGET_TYPE,
            target_id=str(share.pk),
        )
        entry = add_validated_entry(
            share.patient,
            doctor,
            serializer.validated_data["entry_type"],
            serializer.validated_data["payload"],
        )
        return Response(
            MedicalEntryReadSerializer(entry).data,
            status=status.HTTP_201_CREATED,
        )


class DoctorEmergencyAccessCreateView(APIView):
    """Doctor: open a break-glass access from an emergency card token."""

    permission_classes = [IsDoctor]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "emergency_access"

    def post(self, request: Request) -> Response:
        """Identify the patient by card and open a 60-minute access."""
        doctor = active_doctor_profile(request.user)
        serializer = EmergencyAccessCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        card = (
            EmergencyCard.objects.select_related("patient")
            .filter(token=serializer.validated_data["card_token"])
            .first()
        )
        if card is None:
            raise DRFValidationError({"detail": _("Unknown emergency card.")})

        try:
            access = create_emergency_access(
                doctor,
                card.patient,
                reason=serializer.validated_data["reason"],
                comment=serializer.validated_data["comment"],
            )
        except EmergencyAccessError as exc:
            raise DRFValidationError({"detail": _("An emergency access is already open.")}) from exc

        return Response(
            {
                "id": access.pk,
                "patient": access.patient_id,
                "reason": access.reason,
                "expires_at": access.expires_at,
            },
            status=status.HTTP_201_CREATED,
        )


class DoctorEmergencyAccessCloseView(APIView):
    """Doctor: close one of their own emergency accesses."""

    permission_classes = [IsDoctor]

    def post(self, request: Request, pk: int) -> Response:
        """Close the access early; the history remains."""
        doctor = active_doctor_profile(request.user)
        access = get_object_or_404(EmergencyAccess, pk=pk, doctor=doctor)

        close_emergency_access(request.user, access)
        return Response(
            {
                "id": access.pk,
                "ended_at": access.ended_at,
            }
        )


class JournalPagination(PageNumberPagination):
    """Bounded pagination for the patient journal."""

    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100


class PatientJournalView(APIView):
    """Patient: read the journal of every access concerning them."""

    permission_classes = [IsPatient]
    pagination_class = JournalPagination

    def get(self, request: Request) -> Response:
        """Return the patient's own events, newest first."""
        record_access(request.user, "patient.journal.read", target_type="audit_log")

        profile = get_or_create_profile(request.user)
        grant_ids = [
            str(pk)
            for pk in ShareGrant.objects.filter(patient=profile).values_list("pk", flat=True)
        ]
        card_id = EmergencyCard.objects.filter(patient=profile).values_list("pk", flat=True).first()

        conditions = (
            Q(actor_id=request.user.pk)
            | Q(target_type="patient", target_id=str(profile.pk))
            | Q(target_type=TARGET_TYPE, target_id__in=grant_ids)
        )
        if card_id is not None:
            conditions |= Q(target_type="emergency_card", target_id=str(card_id))

        entries = AuditLog.objects.filter(conditions).order_by("-created_at", "-id")
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(entries, request, view=self)
        serializer = JournalEntrySerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)


def _emergency_history_entry(access: EmergencyAccess, now) -> dict[str, object]:
    """Describe one emergency access session for its doctor."""
    active = access.ended_at is None and access.expires_at > now
    return {
        "kind": "emergency",
        "id": access.pk,
        "patient_id": access.patient_id,
        "reason": access.reason,
        "comment": access.comment,
        "started_at": access.started_at.isoformat(),
        "expires_at": access.expires_at.isoformat(),
        "ended_at": access.ended_at.isoformat() if access.ended_at else None,
        "active": active,
    }


def _share_history_entry(grant: ShareGrant, now) -> dict[str, object]:
    """Describe one consented share session for its doctor."""
    active = grant.revoked_at is None and grant.expires_at > now
    return {
        "kind": "share",
        "id": grant.pk,
        "patient_id": grant.patient_id,
        "scope": grant.scope,
        "redeemed_at": grant.redeemed_at.isoformat() if grant.redeemed_at else None,
        "expires_at": grant.expires_at.isoformat(),
        "revoked_at": grant.revoked_at.isoformat() if grant.revoked_at else None,
        "active": active,
    }


class DoctorAccessHistoryView(APIView):
    """Doctor: read the history of their own access sessions (MED-05)."""

    permission_classes = [IsDoctor]
    pagination_class = JournalPagination

    def get(self, request: Request) -> Response:
        """Return emergency and consented accesses, newest first."""
        doctor = active_doctor_profile(request.user)
        record_access(request.user, "doctor.history.read", target_type="audit_log")

        now = timezone.now()
        dated = [
            (access.started_at, _emergency_history_entry(access, now))
            for access in EmergencyAccess.objects.filter(doctor=doctor)
        ]
        dated += [
            (grant.redeemed_at, _share_history_entry(grant, now))
            for grant in ShareGrant.objects.filter(
                doctor=doctor,
                redeemed_at__isnull=False,
            )
        ]
        dated.sort(key=lambda pair: pair[0], reverse=True)

        paginator = self.pagination_class()
        page = paginator.paginate_queryset([entry for _at, entry in dated], request, view=self)
        return paginator.get_paginated_response(page)
