"""Serializers for authentication and second-factor endpoints."""

from __future__ import annotations

from rest_framework import serializers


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
            raise serializers.ValidationError("A credential object is required.")
        return value


class PasskeyAssertionSerializer(serializers.Serializer):
    """Validate an assertion result submitted for login."""

    credential = serializers.JSONField()

    def validate_credential(self, value):
        """Refuse anything that is not a JSON object."""
        if not isinstance(value, dict):
            raise serializers.ValidationError("A credential object is required.")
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
