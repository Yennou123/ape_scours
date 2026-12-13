"""Serializers for second-factor endpoints."""

from __future__ import annotations

from rest_framework import serializers


class TotpCodeSerializer(serializers.Serializer):
    """Validate a six-digit TOTP code."""

    code = serializers.CharField(max_length=10, trim_whitespace=True)


class RecoveryCodeSerializer(serializers.Serializer):
    """Validate a recovery code submission."""

    code = serializers.CharField(max_length=32, trim_whitespace=True)
