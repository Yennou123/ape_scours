"""Serializers for authentication and second-factor endpoints."""

from __future__ import annotations

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers

from apps.accounts.models import User
from apps.accounts.registration import normalize_email


class RegistrationSerializer(serializers.Serializer):
    """Validate patient self-registration."""

    email = serializers.EmailField(max_length=150)
    password = serializers.CharField(
        max_length=128,
        trim_whitespace=False,
        write_only=True,
    )

    def validate_email(self, value: str) -> str:
        """Store a lowercased address, used as the username too."""
        return normalize_email(value)

    def validate(self, attrs: dict) -> dict:
        """Apply the Django password policy before creating anything."""
        candidate = User(username=attrs["email"], email=attrs["email"])
        try:
            validate_password(attrs["password"], candidate)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": list(exc.messages)}) from exc
        return attrs


class EmailTokenSerializer(serializers.Serializer):
    """Validate a signed email-verification token."""

    token = serializers.CharField(max_length=512, trim_whitespace=True)


class LanguageUpdateSerializer(serializers.Serializer):
    """Validate the notification language chosen by an account."""

    language = serializers.ChoiceField(choices=User.Language.choices)


class EmailOnlySerializer(serializers.Serializer):
    """Validate an address for a verification resend."""

    email = serializers.EmailField(max_length=150)

    def validate_email(self, value: str) -> str:
        """Normalise the address exactly like registration does."""
        return normalize_email(value)


class RecoveryDecisionSerializer(serializers.Serializer):
    """Validate a super administrator's decision on a recovery request."""

    approve = serializers.BooleanField()
    note = serializers.CharField(
        max_length=500,
        required=False,
        allow_blank=True,
        default="",
    )


class AccountDeletionRequestSerializer(serializers.Serializer):
    """Validate a patient's account deletion request."""

    reason = serializers.CharField(
        max_length=500,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )


class DeletionDecisionSerializer(RecoveryDecisionSerializer):
    """Validate a super administrator's decision on a deletion request."""


class RecoveryCompleteSerializer(serializers.Serializer):
    """Validate a recovery reset request."""

    token = serializers.CharField(max_length=512, trim_whitespace=True)
    password = serializers.CharField(
        max_length=128,
        trim_whitespace=False,
        write_only=True,
    )


class LoginSerializer(serializers.Serializer):
    """Validate a login submission."""

    username = serializers.CharField(max_length=150, trim_whitespace=True)
    password = serializers.CharField(
        max_length=128,
        trim_whitespace=False,
        write_only=True,
    )
    totp_code = serializers.CharField(
        max_length=10,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )


class TotpCodeSerializer(serializers.Serializer):
    """Validate a six-digit TOTP code."""

    code = serializers.CharField(max_length=10, trim_whitespace=True)


class RecoveryCodeSerializer(serializers.Serializer):
    """Validate a recovery code submission."""

    code = serializers.CharField(max_length=32, trim_whitespace=True)


class PasskeyCredentialSerializer(serializers.Serializer):
    """Validate a WebAuthn registration or assertion result."""

    credential = serializers.JSONField()
    label = serializers.CharField(
        max_length=64,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )

    def validate_credential(self, value):
        """Refuse anything that is not a JSON object."""
        if not isinstance(value, dict):
            raise serializers.ValidationError(_("A credential object is required."))
        return value


class PasskeyAssertionSerializer(serializers.Serializer):
    """Validate an assertion result submitted for login."""

    credential = serializers.JSONField()

    def validate_credential(self, value):
        """Refuse anything that is not a JSON object."""
        if not isinstance(value, dict):
            raise serializers.ValidationError(_("A credential object is required."))
        return value


class PasskeyUsernameSerializer(serializers.Serializer):
    """Let the client narrow the allowed keys to one account."""

    username = serializers.CharField(
        max_length=150,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
