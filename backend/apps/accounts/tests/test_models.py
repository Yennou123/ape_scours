"""Tests for the custom user model."""

from __future__ import annotations

import pytest
from django.core.exceptions import ValidationError

from apps.accounts.models import User

pytestmark = pytest.mark.django_db


def test_user_accepts_each_role() -> None:
    """Every declared role is accepted and persisted."""
    for role in User.Role.values:
        user = User(username=f"user-{role}", role=role)
        user.set_password("fictitious-password-for-tests")
        user.full_clean()
        user.save()

        stored = User.objects.get(pk=user.pk)
        assert stored.role == role


def test_invalid_role_is_rejected() -> None:
    """A role outside the allowed choices fails model validation."""
    user = User(username="invalid-role-user", role="intruder")

    with pytest.raises(ValidationError) as exc_info:
        user.full_clean()

    assert "role" in exc_info.value.message_dict
