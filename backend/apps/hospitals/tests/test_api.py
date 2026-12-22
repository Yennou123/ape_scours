"""Tests for the hospital administration endpoints."""

from __future__ import annotations

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from apps.accounts.models import DeviceSession, User
from apps.audit.models import AuditLog
from apps.hospitals.models import (
    ActivationCode,
    DoctorProfile,
    Hospital,
    HospitalAdminProfile,
)
from apps.hospitals.services import activate_doctor

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh activation throttle counter."""
    cache.clear()


@pytest.fixture
def super_admin() -> User:
    """Return a persisted super administrator."""
    return User.objects.create_user(
        username="fictitious-super-admin",
        password=PASSWORD,
        role=User.Role.SUPER_ADMIN,
    )


@pytest.fixture
def hospital() -> Hospital:
    """Return an active hospital."""
    return Hospital.objects.create(name="Fictitious Hospital", status=Hospital.Status.ACTIVE)


@pytest.fixture
def other_hospital() -> Hospital:
    """Return a second active hospital."""
    return Hospital.objects.create(name="Fictitious Other Hospital", status=Hospital.Status.ACTIVE)


@pytest.fixture
def hospital_admin(hospital: Hospital) -> User:
    """Return an administrator attached to the hospital."""
    user = User.objects.create_user(
        username="fictitious-hospital-admin",
        password=PASSWORD,
        role=User.Role.HOSPITAL_ADMIN,
    )
    HospitalAdminProfile.objects.create(user=user, hospital=hospital)
    return user


@pytest.fixture
def admin_client(client, hospital_admin: User):
    """Return a client logged in as the hospital administrator."""
    client.force_login(hospital_admin)
    return client


def test_patient_cannot_list_hospitals(client) -> None:
    """A patient has no access to hospital administration."""
    patient = User.objects.create_user(
        username="fictitious-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    client.force_login(patient)

    response = client.get(reverse("hospitals"))

    assert response.status_code == 403


def test_hospital_admin_cannot_list_hospitals(admin_client) -> None:
    """Hospital administration belongs to the super administrator."""
    response = admin_client.get(reverse("hospitals"))

    assert response.status_code == 403


def test_super_admin_creates_a_hospital(client, super_admin: User) -> None:
    """A created hospital starts pending and is journalised."""
    client.force_login(super_admin)

    response = client.post(
        reverse("hospitals"), data={"name": "Fictitious New"}, content_type="application/json"
    )

    assert response.status_code == 201
    assert response.json()["status"] == Hospital.Status.PENDING
    assert AuditLog.objects.filter(action="hospital.created").exists()


def test_super_admin_changes_the_status(client, super_admin: User, hospital: Hospital) -> None:
    """Activating a hospital is allowed and journalised."""
    client.force_login(super_admin)

    response = client.patch(
        reverse("hospital-status", kwargs={"pk": hospital.pk}),
        data={"status": Hospital.Status.SUSPENDED},
        content_type="application/json",
    )

    assert response.status_code == 200
    hospital.refresh_from_db()
    assert hospital.status == Hospital.Status.SUSPENDED
    assert AuditLog.objects.filter(action="hospital.suspended").exists()


def test_unknown_status_is_refused(client, super_admin: User, hospital: Hospital) -> None:
    """A status outside the choices is a validation error."""
    client.force_login(super_admin)

    response = client.patch(
        reverse("hospital-status", kwargs={"pk": hospital.pk}),
        data={"status": "intruder"},
        content_type="application/json",
    )

    assert response.status_code == 400
    hospital.refresh_from_db()
    assert hospital.status == Hospital.Status.ACTIVE


def test_admin_lists_only_own_doctors(
    admin_client, hospital: Hospital, other_hospital: Hospital
) -> None:
    """A hospital administrator never sees another hospital's doctors."""
    own = DoctorProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-own-doctor",
            password=PASSWORD,
            role=User.Role.DOCTOR,
        ),
        hospital=hospital,
    )
    DoctorProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-other-doctor",
            password=PASSWORD,
            role=User.Role.DOCTOR,
        ),
        hospital=other_hospital,
    )

    response = admin_client.get(reverse("hospital-doctors"))

    assert response.status_code == 200
    assert [doctor["id"] for doctor in response.json()] == [own.pk]


def test_admin_creates_a_doctor_with_an_activation_code(admin_client, hospital: Hospital) -> None:
    """Registration returns the one-time code, never stored in clear."""
    response = admin_client.post(
        reverse("hospital-doctors"),
        data={"username": "fictitious-new-doctor", "email": "fictitious@example.test"},
        content_type="application/json",
    )

    assert response.status_code == 201
    body = response.json()
    raw_code = body["activation_code"]
    assert body["doctor"]["is_active"] is False
    assert raw_code not in str(AuditLog.objects.values_list("metadata", flat=True))

    activated = activate_doctor(raw_code, PASSWORD)
    assert activated.user.is_active is True


def test_admin_cannot_deactivate_another_hospital_doctor(
    admin_client, other_hospital: Hospital
) -> None:
    """A doctor of another hospital is not reachable."""
    doctor = DoctorProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-outside-doctor",
            password=PASSWORD,
            role=User.Role.DOCTOR,
        ),
        hospital=other_hospital,
    )

    response = admin_client.post(reverse("hospital-doctor-deactivate", kwargs={"pk": doctor.pk}))

    assert response.status_code == 404
    doctor.user.refresh_from_db()
    assert doctor.user.is_active is True


def test_admin_deactivates_a_doctor(admin_client, hospital: Hospital) -> None:
    """Deactivating a doctor of the same hospital succeeds."""
    doctor = DoctorProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-leaving-doctor",
            password=PASSWORD,
            role=User.Role.DOCTOR,
        ),
        hospital=hospital,
    )

    response = admin_client.post(reverse("hospital-doctor-deactivate", kwargs={"pk": doctor.pk}))

    assert response.status_code == 204
    doctor.user.refresh_from_db()
    assert doctor.user.is_active is False
    assert AuditLog.objects.filter(action="doctor.deactivated").exists()


def test_deactivation_cuts_existing_doctor_sessions(admin_client, hospital: Hospital) -> None:
    """A deactivated doctor loses access and its device rows are revoked."""
    doctor = DoctorProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-connected-doctor",
            password=PASSWORD,
            role=User.Role.DOCTOR,
        ),
        hospital=hospital,
    )
    doctor_client = Client()
    logged_in = doctor_client.post(
        reverse("login"),
        {"username": doctor.user.get_username(), "password": PASSWORD},
        content_type="application/json",
    )
    assert logged_in.status_code == 200
    assert doctor_client.get(reverse("me")).status_code == 200

    response = admin_client.post(reverse("hospital-doctor-deactivate", kwargs={"pk": doctor.pk}))

    assert response.status_code == 204
    assert not DeviceSession.objects.filter(user=doctor.user, revoked_at__isnull=True).exists()
    assert doctor_client.get(reverse("me")).status_code in {401, 403}


def test_admin_without_profile_is_refused(client) -> None:
    """An administrator not attached to a hospital is refused."""
    orphan = User.objects.create_user(
        username="fictitious-orphan-admin",
        password=PASSWORD,
        role=User.Role.HOSPITAL_ADMIN,
    )
    client.force_login(orphan)

    response = client.get(reverse("hospital-doctors"))

    assert response.status_code == 403


def test_doctor_cannot_manage_doctors(client) -> None:
    """A doctor has no administrative access."""
    doctor = User.objects.create_user(
        username="fictitious-doctor",
        password=PASSWORD,
        role=User.Role.DOCTOR,
    )
    client.force_login(doctor)

    response = client.get(reverse("hospital-doctors"))

    assert response.status_code == 403


def test_pending_hospital_cannot_register_doctors(
    client, hospital_admin: User, hospital: Hospital
) -> None:
    """Doctors can only be registered by an active hospital."""
    hospital.status = Hospital.Status.PENDING
    hospital.save(update_fields=["status"])
    client.force_login(hospital_admin)

    response = client.post(
        reverse("hospital-doctors"),
        data={"username": "fictitious-blocked-doctor"},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert User.objects.filter(username="fictitious-blocked-doctor").exists() is False


def test_duplicate_username_is_refused(admin_client) -> None:
    """An existing account name is a validation error, not a crash."""
    User.objects.create_user(
        username="fictitious-taken",
        password=PASSWORD,
        role=User.Role.DOCTOR,
    )

    response = admin_client.post(
        reverse("hospital-doctors"),
        data={"username": "fictitious-taken"},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert DoctorProfile.objects.count() == 0


def test_super_admin_creates_a_hospital_admin(
    client, super_admin: User, hospital: Hospital
) -> None:
    """The super administrator can create an administrator for an active hospital."""
    client.force_login(super_admin)

    response = client.post(
        reverse("hospital-admin-create", kwargs={"pk": hospital.pk}),
        data={"username": "fictitious-admin", "email": "fictitious-admin@example.test"},
        content_type="application/json",
    )

    assert response.status_code == 201
    body = response.json()
    assert body["admin"]["is_active"] is False

    profile = HospitalAdminProfile.objects.get(user__username="fictitious-admin")
    assert profile.hospital == hospital
    assert profile.user.is_active is False
    assert AuditLog.objects.filter(action="hospital_admin.registered").exists()

    activation = client.post(
        reverse("activate"),
        data={"code": body["activation_code"], "password": PASSWORD},
        content_type="application/json",
    )

    assert activation.status_code == 200
    assert activation.json() == {"role": "hospital_admin", "activated": True}
    profile.user.refresh_from_db()
    assert profile.user.is_active is True
    assert AuditLog.objects.filter(action="hospital_admin.activated").exists()


@pytest.mark.parametrize(
    "role",
    [User.Role.PATIENT, User.Role.DOCTOR, User.Role.HOSPITAL_ADMIN],
)
def test_only_super_admin_creates_hospital_admins(client, hospital: Hospital, role: str) -> None:
    """No other role may create an administrator account."""
    user = User.objects.create_user(
        username=f"fictitious-{role}-creator",
        password=PASSWORD,
        role=role,
    )
    if role == User.Role.HOSPITAL_ADMIN:
        HospitalAdminProfile.objects.create(user=user, hospital=hospital)
    client.force_login(user)

    response = client.post(
        reverse("hospital-admin-create", kwargs={"pk": hospital.pk}),
        data={"username": "fictitious-forbidden-admin"},
        content_type="application/json",
    )

    assert response.status_code == 403
    assert User.objects.filter(username="fictitious-forbidden-admin").exists() is False


def test_hospital_admin_of_pending_hospital_is_refused(
    client, super_admin: User, hospital: Hospital
) -> None:
    """An administrator cannot be created for a hospital awaiting validation."""
    hospital.status = Hospital.Status.PENDING
    hospital.save(update_fields=["status"])
    client.force_login(super_admin)

    response = client.post(
        reverse("hospital-admin-create", kwargs={"pk": hospital.pk}),
        data={"username": "fictitious-pending-admin"},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert User.objects.filter(username="fictitious-pending-admin").exists() is False


def test_hospital_admin_creation_unknown_hospital(client, super_admin: User) -> None:
    """An unknown hospital identifier is a 404."""
    client.force_login(super_admin)

    response = client.post(
        reverse("hospital-admin-create", kwargs={"pk": 999999}),
        data={"username": "fictitious-orphan-admin"},
        content_type="application/json",
    )

    assert response.status_code == 404


def test_activation_unknown_code_is_generic(client) -> None:
    """An unknown code is refused without revealing anything."""
    response = client.post(
        reverse("activate"),
        data={"code": "ZZZZ-ZZZZ-ZZZZ", "password": PASSWORD},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Code d'activation invalide ou expiré."


def test_activation_expired_code_is_refused(client, super_admin: User, hospital: Hospital) -> None:
    """An expired code cannot activate an account."""
    client.force_login(super_admin)
    response = client.post(
        reverse("hospital-admin-create", kwargs={"pk": hospital.pk}),
        data={"username": "fictitious-expired-admin"},
        content_type="application/json",
    )
    raw_code = response.json()["activation_code"]
    ActivationCode.objects.update(expires_at="2000-01-01T00:00:00Z")

    client.logout()
    activation = client.post(
        reverse("activate"),
        data={"code": raw_code, "password": PASSWORD},
        content_type="application/json",
    )

    assert activation.status_code == 400
    assert User.objects.get(username="fictitious-expired-admin").is_active is False


def test_activation_weak_password_keeps_the_code_unused(
    client, super_admin: User, hospital: Hospital
) -> None:
    """Password policy is enforced before consuming the code."""
    client.force_login(super_admin)
    response = client.post(
        reverse("hospital-admin-create", kwargs={"pk": hospital.pk}),
        data={"username": "fictitious-weak-admin"},
        content_type="application/json",
    )
    raw_code = response.json()["activation_code"]

    client.logout()
    activation = client.post(
        reverse("activate"),
        data={"code": raw_code, "password": "123456"},
        content_type="application/json",
    )

    assert activation.status_code == 400
    assert "password" in activation.json()
    assert ActivationCode.objects.get().used_at is None


def test_activation_of_a_doctor_through_the_public_endpoint(
    client, hospital_admin: User, hospital: Hospital
) -> None:
    """A doctor code is accepted by the same endpoint."""
    client.force_login(hospital_admin)
    created = client.post(
        reverse("hospital-doctors"),
        data={"username": "fictitious-doctor-to-activate"},
        content_type="application/json",
    )
    raw_code = created.json()["activation_code"]

    client.logout()
    activation = client.post(
        reverse("activate"),
        data={"code": raw_code, "password": PASSWORD},
        content_type="application/json",
    )

    assert activation.status_code == 200
    assert activation.json()["role"] == "doctor"
    assert User.objects.get(username="fictitious-doctor-to-activate").is_active is True


def test_activation_of_a_suspended_hospital_is_refused(
    client, super_admin: User, hospital: Hospital
) -> None:
    """Suspending the hospital blocks pending activations."""
    client.force_login(super_admin)
    response = client.post(
        reverse("hospital-admin-create", kwargs={"pk": hospital.pk}),
        data={"username": "fictitious-suspended-admin"},
        content_type="application/json",
    )
    raw_code = response.json()["activation_code"]

    hospital.status = Hospital.Status.SUSPENDED
    hospital.save(update_fields=["status"])

    client.logout()
    activation = client.post(
        reverse("activate"),
        data={"code": raw_code, "password": PASSWORD},
        content_type="application/json",
    )

    assert activation.status_code == 400
    assert User.objects.get(username="fictitious-suspended-admin").is_active is False


def test_activation_is_rate_limited(client) -> None:
    """Repeated guesses are throttled."""
    url = reverse("activate")

    statuses = [
        client.post(
            url,
            data={"code": "ZZZZ-ZZZZ-ZZZZ", "password": PASSWORD},
            content_type="application/json",
        ).status_code
        for _ in range(6)
    ]

    assert statuses[:5] == [400] * 5
    assert statuses[5] == 429
