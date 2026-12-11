"""Tests for the hospital administration endpoints."""

from __future__ import annotations

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.hospitals.models import DoctorProfile, Hospital, HospitalAdminProfile
from apps.hospitals.services import activate_doctor

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"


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
