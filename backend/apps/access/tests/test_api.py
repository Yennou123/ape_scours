"""Tests for the patient share endpoints."""

from __future__ import annotations

from datetime import timedelta

import pytest
from apps.access.models import ShareGrant
from apps.accounts.models import User
from apps.audit.models import AuditLog
from django.urls import reverse
from django.utils import timezone

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"


@pytest.fixture
def patient() -> User:
    """Return a persisted patient."""
    return User.objects.create_user(
        username="fictitious-share-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def other_patient() -> User:
    """Return another persisted patient."""
    return User.objects.create_user(
        username="fictitious-other-share-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )


@pytest.fixture
def auth_client(client, patient: User):
    """Return a client logged in as the patient."""
    client.force_login(patient)
    return client


def create_grant(auth_client, **overrides) -> dict:
    """Create a share through the API and return the response body."""
    payload = {"scope": ShareGrant.Scope.READ, "ttl_minutes": 15}
    payload.update(overrides)

    response = auth_client.post(
        reverse("patient-shares"),
        data=payload,
        content_type="application/json",
    )

    assert response.status_code == 201
    return response.json()


def test_create_returns_the_code_once(auth_client, patient: User) -> None:
    """The code is revealed by the creation call and stored hashed."""
    body = create_grant(auth_client, ttl_minutes=30)

    code = body["code"]
    grant = ShareGrant.objects.get(pk=body["grant"]["id"])
    assert code.count("-") == 2
    assert code not in grant.code_hash
    assert grant.patient.user_id == patient.pk
    assert grant.check_code(code) is True
    assert grant.expires_at <= timezone.now() + timedelta(minutes=30)
    assert body["grant"]["is_usable"] is True
    assert AuditLog.objects.filter(action="share.created").exists()


def test_list_never_exposes_the_code(auth_client, patient: User) -> None:
    """Listing shares returns metadata only."""
    create_grant(auth_client)

    response = auth_client.get(reverse("patient-shares"))

    assert response.status_code == 200
    grant_body = response.json()[0]
    assert "code" not in grant_body
    assert "code_hash" not in grant_body
    assert AuditLog.objects.filter(action="patient.share.list").exists()


def test_list_is_scoped_to_the_caller(auth_client, patient: User, other_patient: User) -> None:
    """Another patient's shares are never listed."""
    from apps.access.services import create_share_grant
    from apps.patients.services import get_or_create_profile

    body = create_grant(auth_client)
    own_id = body["grant"]["id"]
    create_share_grant(
        get_or_create_profile(other_patient),
        scope=ShareGrant.Scope.READ,
    )

    response = auth_client.get(reverse("patient-shares"))

    assert response.status_code == 200
    assert [grant["id"] for grant in response.json()] == [own_id]


def test_revoke_own_share(auth_client, patient: User) -> None:
    """Revoking a share works immediately and is journalised."""
    body = create_grant(auth_client)
    grant_id = body["grant"]["id"]

    response = auth_client.post(reverse("patient-share-revoke", kwargs={"pk": grant_id}))

    assert response.status_code == 200
    assert response.json()["revoked_at"] is not None
    assert response.json()["is_usable"] is False
    assert AuditLog.objects.filter(action="share.revoked").exists()


def test_revoking_another_patient_share_is_not_found(auth_client, other_patient: User) -> None:
    """A share of another patient is unreachable, even with its identifier."""
    from apps.access.services import create_share_grant
    from apps.patients.services import get_or_create_profile

    grant, _ = create_share_grant(
        get_or_create_profile(other_patient),
        scope=ShareGrant.Scope.READ,
    )

    response = auth_client.post(reverse("patient-share-revoke", kwargs={"pk": grant.pk}))

    assert response.status_code == 404
    grant.refresh_from_db()
    assert grant.revoked_at is None
    assert AuditLog.objects.filter(action="patient.share.denied").exists()


@pytest.mark.parametrize("ttl_minutes", [0, -5, 1441])
def test_invalid_ttl_is_refused(auth_client, ttl_minutes: int) -> None:
    """The lifetime is bounded on the server side."""
    response = auth_client.post(
        reverse("patient-shares"),
        data={"scope": ShareGrant.Scope.READ, "ttl_minutes": ttl_minutes},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert "ttl_minutes" in response.json()
    assert ShareGrant.objects.count() == 0


def test_invalid_scope_is_refused(auth_client) -> None:
    """Only declared scopes are accepted."""
    response = auth_client.post(
        reverse("patient-shares"),
        data={"scope": "intruder"},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert "scope" in response.json()
    assert ShareGrant.objects.count() == 0


@pytest.mark.parametrize(
    "role",
    [User.Role.DOCTOR, User.Role.HOSPITAL_ADMIN, User.Role.SUPER_ADMIN],
)
def test_other_roles_are_refused(client, role: str) -> None:
    """Doctors and administrators cannot manage patient shares."""
    user = User.objects.create_user(
        username=f"fictitious-share-{role}",
        password=PASSWORD,
        role=role,
    )
    client.force_login(user)

    assert client.get(reverse("patient-shares")).status_code == 403
    assert (
        client.post(
            reverse("patient-shares"),
            data={"scope": ShareGrant.Scope.READ},
            content_type="application/json",
        ).status_code
        == 403
    )


def test_anonymous_is_refused(client) -> None:
    """An unauthenticated request is refused."""
    response = client.get(reverse("patient-shares"))

    assert response.status_code in {401, 403}
