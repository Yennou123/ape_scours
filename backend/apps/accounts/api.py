"""Authentication and second-factor endpoints.

Only the authenticated user manages their own factors; no endpoint here
returns a stored secret or a stored hash.
"""

from __future__ import annotations

from django.contrib.auth import logout as auth_logout
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views.decorators.csrf import csrf_protect
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.models import TOTPDevice
from apps.accounts.passkeys import (
    PasskeyChallengeError,
    PasskeyError,
    begin_authentication,
    begin_registration,
    describe_credential,
    finish_authentication,
    finish_registration,
    list_credentials,
    remove_credential,
)
from apps.accounts.serializers import (
    LoginSerializer,
    PasskeyAssertionSerializer,
    PasskeyCredentialSerializer,
    PasskeyUsernameSerializer,
    RecoveryCodeSerializer,
    TotpCodeSerializer,
)
from apps.accounts.services import (
    LoginError,
    SecondFactorRequired,
    TotpError,
    confirm_totp,
    consume_recovery_code,
    generate_recovery_codes,
    login_user,
    setup_totp,
    totp_provisioning_uri,
    verify_totp,
)


class CsrfTokenView(APIView):
    """Hand the SPA a CSRF token before its first unsafe request."""

    permission_classes = [AllowAny]

    def get(self, request: Request) -> Response:
        """Return the token and let the CSRF middleware set the cookie."""
        return Response({"csrfToken": get_token(request)})


@method_decorator(csrf_protect, name="dispatch")
class LoginView(APIView):
    """Open a session with a password and, when registered, a TOTP code."""

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request: Request) -> Response:
        """Authenticate the user, refusing ambiguous or partial logins."""
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            user = login_user(request, **serializer.validated_data)
        except SecondFactorRequired:
            return Response(
                {
                    "detail": _("A second factor is required."),
                    "second_factor_required": True,
                },
                status=status.HTTP_401_UNAUTHORIZED,
            )
        except LoginError:
            return Response(
                {"detail": _("Invalid credentials.")},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        return Response({"authenticated": True, "role": user.role})


class LogoutView(APIView):
    """Close the current session."""

    permission_classes = [IsAuthenticated]

    def post(self, request: Request) -> Response:
        """Destroy the session data."""
        auth_logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    """Return the current account state, without any medical data."""

    permission_classes = [IsAuthenticated]

    def get(self, request: Request) -> Response:
        """Describe the signed-in account and its second factor."""
        return Response(
            {
                "username": request.user.get_username(),
                "role": request.user.role,
                "totp_confirmed": TOTPDevice.objects.filter(
                    user=request.user,
                    confirmed_at__isnull=False,
                ).exists(),
            }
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


class PasskeyOptionsView(APIView):
    """Return WebAuthn creation options for the signed-in user."""

    permission_classes = [IsAuthenticated]

    def post(self, request: Request) -> Response:
        """Store the challenge and return the options."""
        return Response(begin_registration(request, request.user))


class PasskeyRegisterView(APIView):
    """Verify a registration ceremony and store the public key."""

    permission_classes = [IsAuthenticated]

    def post(self, request: Request) -> Response:
        """Accept one attestation; the challenge is always consumed."""
        serializer = PasskeyCredentialSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            credential = finish_registration(
                request,
                request.user,
                serializer.validated_data["credential"],
                serializer.validated_data["label"],
            )
        except PasskeyChallengeError as exc:
            raise DRFValidationError({"detail": _("No pending passkey registration.")}) from exc
        except PasskeyError as exc:
            raise DRFValidationError({"detail": _("Passkey registration failed.")}) from exc

        return Response(describe_credential(credential), status=status.HTTP_201_CREATED)


class PasskeyListView(APIView):
    """List the signed-in user's registered passkeys."""

    permission_classes = [IsAuthenticated]

    def get(self, request: Request) -> Response:
        """Return metadata only: no key material, no secret."""
        return Response(
            {
                "credentials": [
                    describe_credential(credential) for credential in list_credentials(request.user)
                ]
            }
        )


class PasskeyDeleteView(APIView):
    """Remove one of the signed-in user's passkeys."""

    permission_classes = [IsAuthenticated]

    def delete(self, request: Request, credential_id: str) -> Response:
        """Refuse another owner's key with a 404."""
        try:
            remove_credential(request.user, credential_id)
        except PasskeyError as exc:
            raise NotFound(_("Unknown passkey.")) from exc
        return Response(status=status.HTTP_204_NO_CONTENT)


@method_decorator(csrf_protect, name="dispatch")
class PasskeyLoginOptionsView(APIView):
    """Return WebAuthn request options; login can stay usernameless."""

    permission_classes = [AllowAny]

    def post(self, request: Request) -> Response:
        """Optionally narrow the allowed keys to one account."""
        serializer = PasskeyUsernameSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(begin_authentication(request, serializer.validated_data["username"]))


@method_decorator(csrf_protect, name="dispatch")
class PasskeyLoginView(APIView):
    """Open a session from a passkey assertion."""

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "passkey"

    def post(self, request: Request) -> Response:
        """Refuse unknown or invalid assertions generically."""
        serializer = PasskeyAssertionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            user = finish_authentication(request, serializer.validated_data["credential"])
        except PasskeyChallengeError:
            return Response(
                {"detail": _("No pending passkey authentication.")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except LoginError:
            return Response(
                {"detail": _("Invalid credentials.")},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        return Response({"authenticated": True, "role": user.role})
