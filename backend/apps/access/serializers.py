"""Serializers for share grants and emergency access.

The share code is returned once, at creation; it is never exposed again.
"""

from __future__ import annotations

from rest_framework import serializers

from apps.access.models import ShareGrant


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
