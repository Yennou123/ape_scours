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
