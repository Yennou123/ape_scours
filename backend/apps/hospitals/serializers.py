"""Serializers for hospitals and doctor accounts.

No serializer here ever exposes medical data: these endpoints handle
administration metadata only.
"""

from __future__ import annotations

from rest_framework import serializers

from apps.hospitals.models import (
    MAX_EMERGENCY_ALERT_THRESHOLD,
    DoctorProfile,
    Hospital,
    HospitalAdminProfile,
)


class HospitalSerializer(serializers.ModelSerializer):
    """Read a hospital."""

    class Meta:
        model = Hospital
        fields = (
            "id",
            "name",
            "status",
            "emergency_access_alert_threshold",
            "created_at",
        )
        read_only_fields = fields


class HospitalCreateSerializer(serializers.Serializer):
    """Validate the creation of a hospital."""

    name = serializers.CharField(max_length=200)


class HospitalStatusSerializer(serializers.Serializer):
    """Validate a status change."""

    status = serializers.ChoiceField(choices=Hospital.Status.choices)


class HospitalThresholdSerializer(serializers.Serializer):
    """Validate an emergency access alert threshold."""

    threshold = serializers.IntegerField(
        min_value=1,
        max_value=MAX_EMERGENCY_ALERT_THRESHOLD,
    )


class DoctorReadSerializer(serializers.ModelSerializer):
    """Read a doctor account."""

    username = serializers.CharField(source="user.username", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    is_active = serializers.BooleanField(source="user.is_active", read_only=True)

    class Meta:
        model = DoctorProfile
        fields = ("id", "username", "email", "is_active", "created_at")
        read_only_fields = fields


class DoctorCreateSerializer(serializers.Serializer):
    """Validate the creation of a doctor account."""

    username = serializers.CharField(max_length=150)
    email = serializers.EmailField(required=False, allow_blank=True, default="")


class HospitalAdminReadSerializer(serializers.ModelSerializer):
    """Read a hospital administrator account."""

    username = serializers.CharField(source="user.username", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    is_active = serializers.BooleanField(source="user.is_active", read_only=True)

    class Meta:
        model = HospitalAdminProfile
        fields = ("id", "username", "email", "is_active", "created_at")
        read_only_fields = fields


class HospitalAdminCreateSerializer(serializers.Serializer):
    """Validate the creation of a hospital administrator account."""

    username = serializers.CharField(max_length=150)
    email = serializers.EmailField(required=False, allow_blank=True, default="")


class ActivationSerializer(serializers.Serializer):
    """Validate a one-time activation submission."""

    code = serializers.CharField(max_length=32, trim_whitespace=True)
    password = serializers.CharField(write_only=True, trim_whitespace=False)
