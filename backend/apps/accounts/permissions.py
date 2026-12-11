"""Role-based DRF permissions.

Every permission here denies by default: an anonymous user, an inactive
account, an unknown role or a role outside the allowed set is refused.
No role implicitly grants access to medical data.
"""

from __future__ import annotations

from typing import Any

from rest_framework.permissions import BasePermission

from apps.accounts.models import User


class HasRole(BasePermission):
    """Allow an active, authenticated user whose role is in ``allowed_roles``."""

    allowed_roles: frozenset[str] = frozenset()

    def has_permission(self, request: Any, view: Any) -> bool:
        """Return ``True`` only for an allowed role; deny everything else."""
        user = getattr(request, "user", None)
        if user is None or not getattr(user, "is_authenticated", False):
            return False
        if not getattr(user, "is_active", False):
            return False

        role = getattr(user, "role", None)
        if role is None:
            return False
        return str(role) in self.allowed_roles


class IsPatient(HasRole):
    """Allow patients only."""

    allowed_roles = frozenset({User.Role.PATIENT.value})


class IsDoctor(HasRole):
    """Allow doctors only."""

    allowed_roles = frozenset({User.Role.DOCTOR.value})


class IsHospitalAdmin(HasRole):
    """Allow hospital administrators only."""

    allowed_roles = frozenset({User.Role.HOSPITAL_ADMIN.value})


class IsSuperAdmin(HasRole):
    """Allow super administrators only."""

    allowed_roles = frozenset({User.Role.SUPER_ADMIN.value})
