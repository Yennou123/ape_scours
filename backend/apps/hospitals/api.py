"""Administration endpoints for hospitals and doctors.

Two scopes:

* the super administrator validates hospitals;
* a hospital administrator manages the doctors of **their** hospital only.

No endpoint returns medical data.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext_lazy as _
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.permissions import IsHospitalAdmin, IsSuperAdmin
from apps.audit.api import record_access
from apps.hospitals.models import DoctorProfile, Hospital, HospitalAdminProfile
from apps.hospitals.serializers import (
    ActivationSerializer,
    DoctorCreateSerializer,
    DoctorReadSerializer,
    HospitalAdminCreateSerializer,
    HospitalAdminReadSerializer,
    HospitalCreateSerializer,
    HospitalSerializer,
    HospitalStatusSerializer,
)
from apps.hospitals.services import (
    ActivationError,
    HospitalNotActive,
    activate_account,
    create_hospital,
    deactivate_doctor,
    register_doctor,
    register_hospital_admin,
    set_hospital_status,
)


def admin_hospital(user) -> Hospital:
    """Return the hospital managed by the administrator, or refuse."""
    profile = HospitalAdminProfile.objects.select_related("hospital").filter(user=user).first()
    if profile is None:
        raise PermissionDenied(_("No hospital is attached to this account."))
    return profile.hospital


class HospitalListCreateView(APIView):
    """Super administrator: list and register hospitals."""

    permission_classes = [IsSuperAdmin]

    def get(self, request: Request) -> Response:
        """List hospitals (administration metadata only)."""
        record_access(request.user, "hospital.list", target_type="hospital")

        hospitals = Hospital.objects.all()
        return Response(HospitalSerializer(hospitals, many=True).data)

    def post(self, request: Request) -> Response:
        """Register a hospital, pending validation."""
        serializer = HospitalCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        hospital = create_hospital(request.user, serializer.validated_data["name"])
        return Response(HospitalSerializer(hospital).data, status=status.HTTP_201_CREATED)


class HospitalStatusView(APIView):
    """Super administrator: activate or suspend a hospital."""

    permission_classes = [IsSuperAdmin]

    def patch(self, request: Request, pk: int) -> Response:
        """Change the status of one hospital."""
        hospital = get_object_or_404(Hospital, pk=pk)
        serializer = HospitalStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        set_hospital_status(request.user, hospital, serializer.validated_data["status"])
        return Response(HospitalSerializer(hospital).data)


class HospitalDoctorListCreateView(APIView):
    """Hospital administrator: list and register doctors of their hospital."""

    permission_classes = [IsHospitalAdmin]

    def get(self, request: Request) -> Response:
        """List the doctors of the administrator's hospital."""
        hospital = admin_hospital(request.user)
        record_access(
            request.user,
            "hospital.doctors.list",
            target_type="hospital",
            target_id=hospital.pk,
        )

        doctors = DoctorProfile.objects.filter(hospital=hospital).select_related("user")
        return Response(DoctorReadSerializer(doctors, many=True).data)

    def post(self, request: Request) -> Response:
        """Register a doctor and return their one-time activation code."""
        hospital = admin_hospital(request.user)
        serializer = DoctorCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            profile, raw_code = register_doctor(
                request.user,
                hospital,
                username=serializer.validated_data["username"],
                email=serializer.validated_data["email"],
            )
        except HospitalNotActive as exc:
            raise DRFValidationError({"detail": _("The hospital is not active.")}) from exc
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict) from exc

        return Response(
            {
                "doctor": DoctorReadSerializer(profile).data,
                "activation_code": raw_code,
            },
            status=status.HTTP_201_CREATED,
        )


class HospitalDoctorDeactivateView(APIView):
    """Hospital administrator: disable one of their doctors."""

    permission_classes = [IsHospitalAdmin]

    def post(self, request: Request, pk: int) -> Response:
        """Deactivate a doctor of the administrator's hospital."""
        hospital = admin_hospital(request.user)
        profile = get_object_or_404(DoctorProfile, pk=pk, hospital=hospital)

        deactivate_doctor(request.user, profile)
        return Response(status=status.HTTP_204_NO_CONTENT)


class HospitalAdminCreateView(APIView):
    """Super administrator: create an administrator for one hospital."""

    permission_classes = [IsSuperAdmin]

    def post(self, request: Request, pk: int) -> Response:
        """Create an inactive administrator and return their one-time code."""
        hospital = get_object_or_404(Hospital, pk=pk)
        serializer = HospitalAdminCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            profile, raw_code = register_hospital_admin(
                request.user,
                hospital,
                username=serializer.validated_data["username"],
                email=serializer.validated_data["email"],
            )
        except HospitalNotActive as exc:
            raise DRFValidationError({"detail": _("The hospital is not active.")}) from exc
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict) from exc

        return Response(
            {
                "admin": HospitalAdminReadSerializer(profile).data,
                "activation_code": raw_code,
            },
            status=status.HTTP_201_CREATED,
        )


class ActivationView(APIView):
    """Public endpoint: consume a one-time activation code.

    Rate limited: the code is the only secret, so guessing must stay costly.
    """

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "activation"

    def post(self, request: Request) -> Response:
        """Activate the account the code belongs to."""
        serializer = ActivationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            role = activate_account(
                serializer.validated_data["code"],
                serializer.validated_data["password"],
            )
        except ActivationError as exc:
            raise DRFValidationError({"detail": _("Invalid or expired activation code.")}) from exc
        except HospitalNotActive as exc:
            raise DRFValidationError({"detail": _("The hospital is not active.")}) from exc
        except DjangoValidationError as exc:
            raise DRFValidationError({"password": exc.messages}) from exc

        return Response({"role": role, "activated": True})
