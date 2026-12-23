"""Patient-facing endpoints.

Every view is restricted to the patient role and scoped to the caller's own
profile: there is no way to read or write another patient's entries, and no
patient listing exists.

Each access is journalised before any medical data is returned.
"""

from __future__ import annotations

from django.http import Http404, HttpResponse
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
from apps.patients.contacts import EmergencyContactError
from apps.patients.export import export_patient_data
from apps.patients.models import MedicalEntry
from apps.patients.pdf import build_emergency_card_pdf, build_patient_pdf
from apps.patients.phone import (
    PhoneVerificationError,
    PhoneVerificationUnavailable,
    phone_status,
    request_verification_code,
    set_sms_notifications,
    verify_phone,
)
from apps.patients.serializers import (
    EmergencyCardSerializer,
    MedicalEntryReadSerializer,
    MedicalEntryWriteSerializer,
    PhoneNotificationsSerializer,
    PhoneRequestSerializer,
    PhoneVerifySerializer,
    SecretCodeSetSerializer,
    SecretCodeVerifySerializer,
)
from apps.patients.services import (
    SecretCodeError,
    SecretCodeLocked,
    add_entry,
    get_or_create_card,
    get_or_create_profile,
    regenerate_card,
    set_secret_code,
    update_entry,
    validate_secret_code,
    verify_secret_code,
)

TARGET_TYPE = "medical_entry"

ACTION_LIST = "patient.entry.list"
ACTION_CREATE = "patient.entry.create"
ACTION_READ = "patient.entry.read"
ACTION_UPDATE = "patient.entry.update"
ACTION_DELETE = "patient.entry.delete"
ACTION_DENIED = "patient.entry.denied"
ACTION_CARD_READ = "patient.card.read"
ACTION_CARD_PDF = "patient.card.pdf"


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
        try:
            entry = add_entry(
                profile,
                serializer.validated_data["entry_type"],
                serializer.validated_data["payload"],
                include_in_emergency=serializer.validated_data["include_in_emergency"],
            )
        except EmergencyContactError as exc:
            raise DRFValidationError({"payload": [_("The emergency contact is invalid.")]}) from exc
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

        if (
            "entry_type" in data
            and entry.entry_type == MedicalEntry.EntryType.EMERGENCY_CONTACT
            and "payload" not in data
        ):
            raise DRFValidationError({"payload": [_("The emergency contact is invalid.")]})

        if "payload" in data:
            try:
                update_entry(entry, data["payload"])
            except EmergencyContactError as exc:
                raise DRFValidationError(
                    {"payload": [_("The emergency contact is invalid.")]}
                ) from exc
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


class PatientEmergencyCardPdfView(APIView):
    """Download the caller's emergency card as a printable PDF (PAT-08)."""

    permission_classes = [IsPatient]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "patient_export"

    def get(self, request: Request) -> HttpResponse:
        """Journal the card download, then render the QR code and identifier."""
        record_access(request.user, ACTION_CARD_PDF, target_type="emergency_card")

        profile = get_or_create_profile(request.user)
        card = get_or_create_card(profile)
        response = HttpResponse(build_emergency_card_pdf(card), content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="ape-scours-emergency-card.pdf"'
        response["Cache-Control"] = "no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class PatientPhoneView(APIView):
    """Read the patient's masked phone and SMS notification state."""

    permission_classes = [IsPatient]

    def get(self, request: Request) -> Response:
        """Return only masked, non-sensitive status values."""
        profile = get_or_create_profile(request.user)
        return Response(phone_status(profile))


class PatientPhoneRequestCodeView(APIView):
    """Send a one-time SMS code to verify a new phone number."""

    permission_classes = [IsPatient]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "phone_otp_request"

    def post(self, request: Request) -> Response:
        """Rate-limit, then send the code through the configured SMS provider."""
        serializer = PhoneRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        profile = get_or_create_profile(request.user)
        try:
            request_verification_code(profile, serializer.validated_data["phone"])
        except PhoneVerificationUnavailable:
            return Response(
                {"detail": _("SMS delivery is currently unavailable.")},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except PhoneVerificationError as exc:
            raise DRFValidationError({"detail": _("The phone number is invalid.")}) from exc
        return Response({"sent": True}, status=status.HTTP_202_ACCEPTED)


class PatientPhoneVerifyView(APIView):
    """Verify the phone number with the received one-time code."""

    permission_classes = [IsPatient]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "phone_otp_verify"

    def post(self, request: Request) -> Response:
        """Check the code; five failures invalidate the challenge."""
        serializer = PhoneVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        profile = get_or_create_profile(request.user)
        try:
            verify_phone(profile, serializer.validated_data["code"])
        except PhoneVerificationError as exc:
            raise DRFValidationError({"detail": _("The code is invalid or expired.")}) from exc
        return Response({"verified": True, **phone_status(profile)})


class PatientPhoneNotificationsView(APIView):
    """Turn SMS notifications on or off for the verified phone number."""

    permission_classes = [IsPatient]

    def post(self, request: Request) -> Response:
        """Require a verified number before SMS notifications can be enabled."""
        serializer = PhoneNotificationsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        profile = get_or_create_profile(request.user)
        try:
            set_sms_notifications(profile, serializer.validated_data["enabled"])
        except PhoneVerificationError as exc:
            raise DRFValidationError({"detail": _("Verify a phone number first.")}) from exc
        return Response(phone_status(profile))


class PatientExportView(APIView):
    """Export the caller's portable record as a JSON attachment (PAT-05)."""

    permission_classes = [IsPatient]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "patient_export"

    def get(self, request: Request) -> Response:
        """Journal the export, then decrypt and return the record."""
        profile = get_or_create_profile(request.user)
        record_access(
            request.user,
            "patient.export",
            target_type="patient",
            target_id=str(profile.pk),
        )

        response = Response(export_patient_data(profile))
        response["Content-Disposition"] = f'attachment; filename="dossier-{profile.pk}.json"'
        response["Cache-Control"] = "no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class PatientExportPdfView(APIView):
    """Export the caller's record as a printable PDF attachment (PAT-05)."""

    permission_classes = [IsPatient]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "patient_export"

    def get(self, request: Request) -> HttpResponse:
        """Journal the export, then decrypt and render the PDF."""
        profile = get_or_create_profile(request.user)
        record_access(
            request.user,
            "patient.export.pdf",
            target_type="patient",
            target_id=str(profile.pk),
        )

        response = HttpResponse(build_patient_pdf(profile), content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="ape-scours-record.pdf"'
        response["Cache-Control"] = "no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class PatientSecretCodeView(APIView):
    """Set or change the file secret code."""

    permission_classes = [IsPatient]

    def post(self, request: Request) -> Response:
        """Store a new Argon2 hash; a change requires the current code."""
        serializer = SecretCodeSetSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        profile = get_or_create_profile(request.user)
        try:
            validate_secret_code(serializer.validated_data["code"])
        except SecretCodeError as exc:
            raise DRFValidationError({"detail": _("The secret code is invalid.")}) from exc

        try:
            set_secret_code(
                profile,
                serializer.validated_data["code"],
                current_code=serializer.validated_data["current_code"],
            )
        except SecretCodeLocked:
            return Response(
                {"detail": _("The secret code is temporarily locked.")},
                status=status.HTTP_423_LOCKED,
            )
        except SecretCodeError as exc:
            raise DRFValidationError(
                {"detail": _("The current secret code is incorrect.")}
            ) from exc

        return Response({"updated": True})


class PatientSecretCodeVerifyView(APIView):
    """Verify the file secret code before unlocking the full file."""

    permission_classes = [IsPatient]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "secret_code"

    def post(self, request: Request) -> Response:
        """Accept or refuse the code; five failures lock it temporarily."""
        serializer = SecretCodeVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        profile = get_or_create_profile(request.user)
        try:
            valid = verify_secret_code(profile, serializer.validated_data["code"])
        except SecretCodeLocked:
            return Response(
                {"detail": _("The secret code is temporarily locked.")},
                status=status.HTTP_423_LOCKED,
            )
        except SecretCodeError as exc:
            raise DRFValidationError({"detail": _("No secret code is set.")}) from exc

        if not valid:
            raise DRFValidationError({"detail": _("Invalid secret code.")})

        return Response({"valid": True})
