"""Second-factor endpoints.

Only the authenticated user manages their own factors; no endpoint here
returns a stored secret or a stored hash.
"""

from __future__ import annotations

from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.models import TOTPDevice
from apps.accounts.serializers import RecoveryCodeSerializer, TotpCodeSerializer
from apps.accounts.services import (
    TotpError,
    confirm_totp,
    consume_recovery_code,
    generate_recovery_codes,
    setup_totp,
    totp_provisioning_uri,
    verify_totp,
)


class TotpSetupView(APIView):
    """Start or reset the TOTP registration."""

    permission_classes = [IsAuthenticated]

    def post(self, request: Request) -> Response:
        """Return the secret and otpauth URI, once."""
        _, secret = setup_totp(request.user)
        return Response(
            {
                "secret": secret,
                "provisioning_uri": totp_provisioning_uri(request.user, secret),
            }
        )


class TotpVerifyView(APIView):
    """Confirm a pending device, or verify a code on a confirmed one."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "totp_verify"

    def post(self, request: Request) -> Response:
        """Accept a single unused code."""
        serializer = TotpCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        code = serializer.validated_data["code"]

        device = TOTPDevice.objects.filter(user=request.user).first()
        try:
            if device is not None and device.is_confirmed:
                verify_totp(request.user, code)
            else:
                confirm_totp(request.user, code)
        except TotpError as exc:
            raise DRFValidationError({"detail": _("Invalid second factor.")}) from exc

        return Response({"confirmed": True})


class RecoveryCodesView(APIView):
    """Regenerate the ten one-time recovery codes."""

    permission_classes = [IsAuthenticated]

    def post(self, request: Request) -> Response:
        """Return the new codes, once; previous ones stop working."""
        return Response({"codes": generate_recovery_codes(request.user)})


class RecoveryCodeConsumeView(APIView):
    """Consume one recovery code during account recovery."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "recovery_code"

    def post(self, request: Request) -> Response:
        """Accept a code exactly once."""
        serializer = RecoveryCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        if not consume_recovery_code(request.user, serializer.validated_data["code"]):
            raise DRFValidationError({"detail": _("Invalid recovery code.")})

        return Response({"valid": True})
