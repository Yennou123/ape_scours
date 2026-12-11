"""Tests for role-based permissions."""

from __future__ import annotations

import pytest
from django.contrib.auth.models import AnonymousUser
from rest_framework.test import APIRequestFactory

from apps.accounts.models import User
from apps.accounts.permissions import (
    HasRole,
    IsDoctor,
    IsHospitalAdmin,
    IsPatient,
    IsSuperAdmin,
)

pytestmark = pytest.mark.django_db

PERMISSION_BY_ROLE = {
    User.Role.PATIENT: IsPatient,
    User.Role.DOCTOR: IsDoctor,
    User.Role.HOSPITAL_ADMIN: IsHospitalAdmin,
    User.Role.SUPER_ADMIN: IsSuperAdmin,
}

REFUSAL_CASES = [
    (permission_class, other_role)
    for permission_class in PERMISSION_BY_ROLE.values()
    for other_role in PERMISSION_BY_ROLE
    if PERMISSION_BY_ROLE[other_role] is not permission_class
]


def build_request(user) -> object:
    """Return a DRF request carrying ``user``."""
    request = APIRequestFactory().get("/")
    request.user = user
    return request


def make_user(role: str, *, is_active: bool = True) -> User:
    """Create a persisted user with the given role."""
    return User.objects.create_user(
        username=f"fictitious-{role}-{is_active}",
        password="fictitious-password-for-tests",
        role=role,
        is_active=is_active,
    )


@pytest.mark.parametrize(("role", "permission_class"), PERMISSION_BY_ROLE.items())
def test_role_is_allowed_by_its_permission(role: str, permission_class) -> None:
    """Each role is accepted by the matching permission."""
    user = make_user(role)

    assert permission_class().has_permission(build_request(user), None) is True


@pytest.mark.parametrize(("permission_class", "other_role"), REFUSAL_CASES)
def test_role_is_refused_by_other_permissions(permission_class, other_role: str) -> None:
    """A role never gets access through another role's permission."""
    user = make_user(other_role)

    assert permission_class().has_permission(build_request(user), None) is False


def test_anonymous_user_is_refused() -> None:
    """An unauthenticated request is refused by every permission."""
    request = APIRequestFactory().get("/")
    request.user = AnonymousUser()

    for permission_class in PERMISSION_BY_ROLE.values():
        assert permission_class().has_permission(request, None) is False


def test_inactive_user_is_refused() -> None:
    """A deactivated account loses its access immediately."""
    user = make_user(User.Role.DOCTOR, is_active=False)

    assert IsDoctor().has_permission(build_request(user), None) is False


def test_unknown_role_is_refused() -> None:
    """A role outside the declared choices grants nothing."""
    user = make_user(User.Role.PATIENT)
    user.role = "intruder"

    for permission_class in PERMISSION_BY_ROLE.values():
        assert permission_class().has_permission(build_request(user), None) is False


def test_base_permission_denies_by_default() -> None:
    """The base permission allows nobody until roles are declared."""
    user = make_user(User.Role.DOCTOR)

    assert HasRole().has_permission(build_request(user), None) is False


def test_super_admin_does_not_gain_doctor_access() -> None:
    """An administrator never inherits medical access through another role."""
    admin = make_user(User.Role.SUPER_ADMIN)
    hospital_admin = make_user(User.Role.HOSPITAL_ADMIN)

    assert IsDoctor().has_permission(build_request(admin), None) is False
    assert IsDoctor().has_permission(build_request(hospital_admin), None) is False


@pytest.mark.urls("apps.accounts.tests.urls")
def test_doctor_view_allows_doctor(client) -> None:
    """The protected view answers 200 for a logged-in doctor."""
    client.force_login(make_user(User.Role.DOCTOR))

    response = client.get("/doctor-only/")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.urls("apps.accounts.tests.urls")
def test_doctor_view_refuses_patient(client) -> None:
    """The protected view answers 403 for a logged-in patient."""
    client.force_login(make_user(User.Role.PATIENT))

    response = client.get("/doctor-only/")

    assert response.status_code == 403


@pytest.mark.urls("apps.accounts.tests.urls")
def test_doctor_view_refuses_anonymous(client) -> None:
    """The protected view refuses an unauthenticated request."""
    response = client.get("/doctor-only/")

    assert response.status_code in {401, 403}
