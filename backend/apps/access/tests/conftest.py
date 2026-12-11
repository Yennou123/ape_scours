"""Shared fixtures for access tests."""

from __future__ import annotations

import base64

import pytest
from apps.accounts.models import User
from apps.hospitals.models import DoctorProfile, Hospital
from apps.patients import crypto
from apps.patients.models import PatientProfile

PASSWORD = "Quartz-Lantern-42!"

TEST_MASTER_KEY = base64.b64encode(b"m" * crypto.KEY_SIZE).decode("ascii")


@pytest.fixture(autouse=True)
def configured_master_key(settings) -> None:
    """Use a deterministic master key in every access test."""
    settings.MASTER_KEY = TEST_MASTER_KEY


@pytest.fixture
def patient_profile() -> PatientProfile:
    """Return a persisted patient profile.

    Access logic never decrypts the medical payload, so a placeholder wrapped
    key is enough here.
    """
    user = User.objects.create_user(
        username="fictitious-access-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    return PatientProfile.objects.create(user=user, wrapped_data_key="v1:fictitious")


@pytest.fixture
def other_patient_profile() -> PatientProfile:
    """Return a second persisted patient profile."""
    user = User.objects.create_user(
        username="fictitious-other-access-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    return PatientProfile.objects.create(user=user, wrapped_data_key="v1:fictitious")


@pytest.fixture
def hospital() -> Hospital:
    """Return an active hospital."""
    return Hospital.objects.create(name="Fictitious Access Hospital", status=Hospital.Status.ACTIVE)


@pytest.fixture
def doctor(hospital: Hospital) -> DoctorProfile:
    """Return a persisted doctor."""
    user = User.objects.create_user(
        username="fictitious-access-doctor",
        password=PASSWORD,
        role=User.Role.DOCTOR,
    )
    return DoctorProfile.objects.create(user=user, hospital=hospital)


@pytest.fixture
def other_doctor(hospital: Hospital) -> DoctorProfile:
    """Return a second persisted doctor."""
    user = User.objects.create_user(
        username="fictitious-other-access-doctor",
        password=PASSWORD,
        role=User.Role.DOCTOR,
    )
    return DoctorProfile.objects.create(user=user, hospital=hospital)
