"""Authentication and second-factor endpoints.

Only the authenticated user manages their own factors; no endpoint here
returns a stored secret or a stored hash.
"""

from __future__ import annotations

from django.contrib.auth import logout as auth_logout
from django.db import transaction
from django.middleware.csrf import get_token
from django.utils import timezone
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

from apps.accounts.deletion import (
    DeletionRequestError,
    DeletionStateError,
    decide_deletion_request,
    deletion_requests,
    execute_deletion_request,
    file_deletion_request,
    latest_deletion_request,
)
from apps.accounts.models import DeviceSession, TOTPDevice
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
from apps.accounts.permissions import IsPatient, IsSuperAdmin
from apps.accounts.recovery import (
    RecoveryDelayError,
    RecoveryPasswordError,
    RecoveryStateError,
    RecoveryTokenError,
    complete_recovery,
    decide_recovery,
    eligible_at,
    pending_recovery_requests,
    request_recovery,
)
from apps.accounts.registration import (
    VerificationError,
    register_patient,
    resend_verification,
    verify_email_token,
)
from apps.accounts.serializers import (
    AccountDeletionRequestSerializer,
    DeletionDecisionSerializer,
    EmailOnlySerializer,
    EmailTokenSerializer,
    LanguageUpdateSerializer,
    LoginSerializer,
    PasskeyAssertionSerializer,
    PasskeyCredentialSerializer,
    PasskeyUsernameSerializer,
    RecoveryCodeSerializer,
    RecoveryCompleteSerializer,
    RecoveryDecisionSerializer,
    RegistrationSerializer,
    TotpCodeSerializer,
)
from apps.accounts.services import (
    LoginError,
    SecondFactorRequired,
    TotpError,
    confirm_totp,
    consume_recovery_code,
    generate_recovery_codes,
    hash_session_key,
    login_user,
    revoke_current_device_session,
    setup_totp,
    totp_provisioning_uri,
    verify_totp,
)
from apps.audit.api import record_access
from apps.audit.services import record_event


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
        """Destroy the session data and revoke its device row."""
        revoke_current_device_session(request)
        auth_logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    """Return the current account state, without any medical data."""

    permission_classes = [IsAuthenticated]

    @staticmethod
    def _payload(user) -> dict[str, object]:
        """Describe the account and its second factor, never medical data."""
        return {
            "username": user.get_username(),
            "role": user.role,
            "totp_confirmed": TOTPDevice.objects.filter(
                user=user,
                confirmed_at__isnull=False,
            ).exists(),
            "language": user.language,
        }

    def get(self, request: Request) -> Response:
        """Describe the signed-in account and its second factor."""
        return Response(self._payload(request.user))

    def patch(self, request: Request) -> Response:
        """Store the caller's notification language."""
        serializer = LanguageUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        request.user.language = serializer.validated_data["language"]
        request.user.save(update_fields=["language"])
        return Response(self._payload(request.user))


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
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "passkey_options"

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


def _describe_device_session(row: DeviceSession, current_hash: str) -> dict[str, object]:
    """Serialise a device session without its key or hash."""
    return {
        "id": row.pk,
        "user_agent": row.user_agent,
        "created_at": row.created_at.isoformat(),
        "last_seen_at": row.last_seen_at.isoformat(),
        "expires_at": row.expires_at.isoformat(),
        "current": row.session_key_hash == current_hash,
    }


class DeviceSessionListView(APIView):
    """List the signed-in user's active devices."""

    permission_classes = [IsAuthenticated]

    def get(self, request: Request) -> Response:
        """Return active sessions, flagging the current one."""
        current_hash = hash_session_key(request.session.session_key or "")
        rows = DeviceSession.objects.filter(
            user=request.user,
            revoked_at__isnull=True,
            expires_at__gt=timezone.now(),
        ).order_by("-last_seen_at")
        return Response({"sessions": [_describe_device_session(row, current_hash) for row in rows]})


class DeviceSessionDetailView(APIView):
    """Revoke one of the signed-in user's devices."""

    permission_classes = [IsAuthenticated]

    def delete(self, request: Request, pk: int) -> Response:
        """Mark the session revoked; the target device is logged out next time."""
        row = DeviceSession.objects.filter(
            user=request.user,
            pk=pk,
            revoked_at__isnull=True,
        ).first()
        if row is None:
            raise NotFound(_("Unknown session."))

        with transaction.atomic():
            row.revoked_at = timezone.now()
            row.save(update_fields=["revoked_at"])
            record_event(
                request.user,
                "auth.session_revoked",
                target_type="device_session",
                target_id=row.pk,
            )

        if row.session_key_hash == hash_session_key(request.session.session_key or ""):
            auth_logout(request)

        return Response(status=status.HTTP_204_NO_CONTENT)


@method_decorator(csrf_protect, name="dispatch")
class RegisterView(APIView):
    """Create a pending patient account and email its activation link."""

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "register"

    def post(self, request: Request) -> Response:
        """Always answer the same way, whether the address is new or not."""
        serializer = RegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        register_patient(
            serializer.validated_data["email"],
            serializer.validated_data["password"],
        )
        return Response(
            {"detail": _("If the address can be registered, a verification email has been sent.")},
            status=status.HTTP_202_ACCEPTED,
        )


@method_decorator(csrf_protect, name="dispatch")
class VerifyEmailView(APIView):
    """Activate an account from its signed email token."""

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "verify_email"

    def post(self, request: Request) -> Response:
        """Accept a token once; a valid token is idempotent."""
        serializer = EmailTokenSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            verify_email_token(serializer.validated_data["token"])
        except VerificationError as exc:
            raise DRFValidationError(
                {"detail": _("Invalid or expired verification link.")}
            ) from exc
        return Response({"verified": True})


@method_decorator(csrf_protect, name="dispatch")
class ResendVerificationView(APIView):
    """Send a fresh activation link to a pending account."""

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "resend_verification"

    def post(self, request: Request) -> Response:
        """Stay generic: unknown or verified addresses get the same answer."""
        serializer = EmailOnlySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        resend_verification(serializer.validated_data["email"])
        return Response(
            {"detail": _("If the address is pending, a verification email has been sent.")},
            status=status.HTTP_202_ACCEPTED,
        )


@method_decorator(csrf_protect, name="dispatch")
class RecoveryRequestView(APIView):
    """File a lost-everything account recovery request."""

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "recovery_request"

    def post(self, request: Request) -> Response:
        """Answer generically, whether the address has an account or not."""
        serializer = EmailOnlySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        request_recovery(serializer.validated_data["email"])
        return Response(
            {"detail": _("If the address has an account, a recovery request has been recorded.")},
            status=status.HTTP_202_ACCEPTED,
        )


@method_decorator(csrf_protect, name="dispatch")
class RecoveryCompleteView(APIView):
    """Reset the password with an approved, matured recovery token."""

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "recovery_complete"

    def post(self, request: Request) -> Response:
        """Apply the reset and show the new recovery codes exactly once."""
        serializer = RecoveryCompleteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            _user, codes = complete_recovery(
                serializer.validated_data["token"],
                serializer.validated_data["password"],
            )
        except RecoveryPasswordError as exc:
            raise DRFValidationError({"password": exc.messages}) from exc
        except (RecoveryTokenError, RecoveryDelayError) as exc:
            raise DRFValidationError(
                {"detail": _("Invalid or unavailable recovery link.")}
            ) from exc

        return Response({"reset": True, "recoveryCodes": codes})


def _describe_recovery_request(row) -> dict[str, object]:
    """Serialise a recovery request for the super administrator."""
    return {
        "id": row.pk,
        "reference": row.reference,
        "status": row.status,
        "user_id": row.user_id,
        "username": row.user.get_username(),
        "requested_at": row.requested_at.isoformat(),
        "eligible_at": eligible_at(row).isoformat(),
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "decided_by": row.decided_by_id,
        "decision_note": row.decision_note,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
    }


class RecoveryRequestListView(APIView):
    """List recovery requests for the super administrator."""

    permission_classes = [IsSuperAdmin]

    def get(self, request: Request) -> Response:
        """Return pending and approved requests, newest first."""
        rows = pending_recovery_requests()
        return Response({"requests": [_describe_recovery_request(row) for row in rows]})


class RecoveryRequestDecisionView(APIView):
    """Approve or reject a pending recovery request."""

    permission_classes = [IsSuperAdmin]

    def post(self, request: Request, pk: int) -> Response:
        """Record the human decision and notify the patient."""
        serializer = RecoveryDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            row, sent = decide_recovery(
                pk,
                request.user,
                approve=serializer.validated_data["approve"],
                note=serializer.validated_data["note"],
            )
        except RecoveryStateError as exc:
            raise NotFound(_("Unknown recovery request.")) from exc

        return Response({"status": row.status, "email_sent": sent})


def _describe_deletion_request(row) -> dict[str, object]:
    """Serialise a deletion request for its owner, without internal notes."""
    return {
        "id": row.pk,
        "reference": row.reference,
        "status": row.status,
        "reason": row.reason,
        "requested_at": row.requested_at.isoformat(),
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
    }


@method_decorator(csrf_protect, name="dispatch")
class AccountDeletionRequestView(APIView):
    """Patient: file or read their own account deletion request."""

    permission_classes = [IsPatient]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "deletion_request"

    def get_throttles(self):
        """Rate-limit filings only; reading the status stays free."""
        if self.request.method != "POST":
            return []
        return super().get_throttles()

    def get(self, request: Request) -> Response:
        """Return the latest deletion request of the caller, if any."""
        record_access(
            request.user,
            "patient.deletion_request.read",
            target_type="account_deletion_request",
        )
        row = latest_deletion_request(request.user)
        return Response({"request": _describe_deletion_request(row) if row else None})

    def post(self, request: Request) -> Response:
        """File a deletion request; a second filing reuses the pending one."""
        serializer = AccountDeletionRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            row, created = file_deletion_request(
                request.user,
                serializer.validated_data["reason"],
            )
        except DeletionRequestError as exc:
            raise DRFValidationError({"reason": _("Invalid reason.")}) from exc

        return Response(
            {"request": _describe_deletion_request(row)},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


def _describe_admin_deletion_request(row) -> dict[str, object]:
    """Serialise a deletion request for the super administrator."""
    user = row.user
    return {
        "id": row.pk,
        "reference": row.reference,
        "status": row.status,
        "reason": row.reason,
        "user_id": user.pk if user else None,
        "username": user.get_username() if user else None,
        "email": user.email if user else None,
        "requested_at": row.requested_at.isoformat(),
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "decided_by": row.decided_by_id,
        "decision_note": row.decision_note,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
    }


class DeletionRequestListView(APIView):
    """Super administrator: list every account deletion request."""

    permission_classes = [IsSuperAdmin]

    def get(self, request: Request) -> Response:
        """Return the requests, newest first, with the applicant details."""
        record_access(
            request.user,
            "super.deletion_requests.read",
            target_type="account_deletion_request",
        )
        rows = deletion_requests()
        return Response({"requests": [_describe_admin_deletion_request(row) for row in rows]})


class DeletionRequestDecisionView(APIView):
    """Super administrator: approve or reject a pending deletion request."""

    permission_classes = [IsSuperAdmin]

    def post(self, request: Request, pk: int) -> Response:
        """Record the human decision and notify the patient by email."""
        serializer = DeletionDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            row = decide_deletion_request(
                pk,
                request.user,
                approve=serializer.validated_data["approve"],
                note=serializer.validated_data["note"],
            )
        except DeletionStateError as exc:
            raise NotFound(_("Unknown deletion request.")) from exc
        return Response({"request": _describe_admin_deletion_request(row)})


class DeletionRequestExecuteView(APIView):
    """Super administrator: delete the account of an approved request."""

    permission_classes = [IsSuperAdmin]

    def post(self, request: Request, pk: int) -> Response:
        """Erase the account and its medical data, keeping the request record."""
        try:
            row = execute_deletion_request(pk, request.user)
        except DeletionStateError as exc:
            raise NotFound(_("Unknown deletion request.")) from exc
        return Response({"request": _describe_admin_deletion_request(row)})
