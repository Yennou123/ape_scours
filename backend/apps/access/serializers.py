"""Serializers for share grants and emergency access.

The share code is returned once, at creation; it is never exposed again.
"""

from __future__ import annotations

from rest_framework import serializers

from apps.access.models import EmergencyAccess, ShareGrant


class ShareGrantSerializer(serializers.ModelSerializer):
    """Read a share without ever exposing its code."""

    is_usable = serializers.BooleanField(read_only=True)
    allows_write = serializers.BooleanField(read_only=True)

    class Meta:
        model = ShareGrant
        fields = (
            "id",
            "scope",
            "created_at",
            "expires_at",
            "redeemed_at",
            "revoked_at",
            "is_usable",
            "allows_write",
        )
        read_only_fields = fields


class ShareGrantCreateSerializer(serializers.Serializer):
    """Validate the creation of a share."""

    scope = serializers.ChoiceField(choices=ShareGrant.Scope.choices)
    ttl_minutes = serializers.IntegerField(min_value=1, max_value=1440, default=15)


class ShareRedeemSerializer(serializers.Serializer):
    """Validate the redemption of a share code."""

    code = serializers.CharField(max_length=32, trim_whitespace=True)


class EmergencyAccessCreateSerializer(serializers.Serializer):
    """Validate a break-glass access request."""

    card_token = serializers.CharField(max_length=64, trim_whitespace=True)
    reason = serializers.ChoiceField(choices=EmergencyAccess.Reason.choices)
    comment = serializers.CharField(
        max_length=500,
        required=False,
        allow_blank=True,
        default="",
    )


class JournalEntrySerializer(serializers.Serializer):
    """Read one audit entry as seen by the patient.

    Raw action codes are returned so the interface can translate them; no
    medical payload and no technical metadata is exposed.
    """

    created_at = serializers.DateTimeField(read_only=True)
    action = serializers.CharField(read_only=True)
    actor_role = serializers.CharField(read_only=True)
    target_type = serializers.CharField(read_only=True)
    target_id = serializers.CharField(read_only=True)
    category = serializers.SerializerMethodField()

    def get_category(self, log) -> str:
        """Group the event for the patient interface."""
        action = log.action
        if action.startswith(("emergency", "doctor.emergency")):
            return "emergency"
        if action.startswith(("share", "patient.share", "doctor.share")):
            return "share"
        return "account"
