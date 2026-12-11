"""Tests for hospital, doctor and activation code models."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.auth.hashers import identify_hasher, make_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.utils import timezone

from apps.accounts.models import User
from apps.hospitals.models import ActivationCode, DoctorProfile, Hospital, HospitalAdminProfile

pytestmark = pytest.mark.django_db

RAW_CODE = "ABCD-EFGH-IJKL"


@pytest.fixture
def hospital() -> Hospital:
    """Return a persisted hospital."""
    return Hospital.objects.create(name="Fictitious Hospital")


@pytest.fixture
def doctor_user() -> User:
    """Return a persisted doctor account."""
    return User.objects.create_user(
        username="fictitious-doctor",
        password="fictitious-password-for-tests",
        role=User.Role.DOCTOR,
    )


@pytest.fixture
def doctor_profile(doctor_user: User, hospital: Hospital) -> DoctorProfile:
    """Return a doctor attached to the hospital."""
    return DoctorProfile.objects.create(user=doctor_user, hospital=hospital)


def make_activation(
    profile: DoctorProfile, *, hours: int = 72, used: bool = False
) -> ActivationCode:
    """Create an activation code for a doctor."""
    return ActivationCode.objects.create(
        doctor=profile,
        code_hash=make_password(RAW_CODE),
        expires_at=timezone.now() + timedelta(hours=hours),
        used_at=timezone.now() if used else None,
    )


def test_hospital_starts_pending() -> None:
    """A new hospital is never usable before validation."""
    hospital = Hospital.objects.create(name="Fictitious Hospital")

    assert hospital.status == Hospital.Status.PENDING
    assert hospital.is_active is False


def test_hospital_becomes_active() -> None:
    """Only the active status unlocks doctor sign-in."""
    hospital = Hospital.objects.create(name="Fictitious Hospital", status=Hospital.Status.ACTIVE)

    assert hospital.is_active is True


def test_invalid_hospital_status_is_rejected() -> None:
    """A status outside the declared choices fails validation."""
    hospital = Hospital(name="Fictitious Hospital", status="intruder")

    with pytest.raises(ValidationError) as exc_info:
        hospital.full_clean()

    assert "status" in exc_info.value.message_dict


def test_doctor_profile_links_user_and_hospital(doctor_profile: DoctorProfile) -> None:
    """A doctor belongs to exactly one hospital."""
    assert doctor_profile.user.role == User.Role.DOCTOR
    assert doctor_profile.hospital.name == "Fictitious Hospital"
    assert doctor_profile.user.doctor_profile == doctor_profile


def test_doctor_profile_is_unique_per_user(doctor_user: User, hospital: Hospital) -> None:
    """A user cannot hold two doctor profiles."""
    DoctorProfile.objects.create(user=doctor_user, hospital=hospital)

    with pytest.raises(IntegrityError), transaction.atomic():
        DoctorProfile.objects.create(user=doctor_user, hospital=hospital)


def test_hospital_with_doctors_cannot_be_deleted(doctor_profile: DoctorProfile) -> None:
    """Deleting a hospital would orphan its doctors: it is refused."""
    with pytest.raises(ProtectedError):
        doctor_profile.hospital.delete()


def test_deleting_doctor_profile_removes_its_code(doctor_profile: DoctorProfile) -> None:
    """The activation code disappears with the doctor."""
    make_activation(doctor_profile)

    doctor_profile.delete()

    assert ActivationCode.objects.count() == 0


def test_activation_code_is_argon2_hashed(doctor_profile: DoctorProfile) -> None:
    """The raw code is never stored."""
    activation = make_activation(doctor_profile)

    assert identify_hasher(activation.code_hash).algorithm == "argon2"
    assert RAW_CODE not in activation.code_hash


def test_activation_code_expiry(doctor_profile: DoctorProfile) -> None:
    """Expired codes are unusable."""
    valid = make_activation(doctor_profile)
    expired = make_activation(
        DoctorProfile.objects.create(
            user=User.objects.create_user(
                username="fictitious-expired-doctor",
                password="fictitious-password-for-tests",
                role=User.Role.DOCTOR,
            ),
            hospital=doctor_profile.hospital,
        ),
        hours=-1,
    )

    assert valid.is_expired is False
    assert valid.is_usable is True
    assert expired.is_expired is True
    assert expired.is_usable is False


def test_used_code_is_not_usable(doctor_profile: DoctorProfile) -> None:
    """A consumed code cannot be used twice."""
    activation = make_activation(doctor_profile, used=True)

    assert activation.is_usable is False
    assert activation.check_code(RAW_CODE) is True


def test_code_check_matches_only_the_right_code(doctor_profile: DoctorProfile) -> None:
    """Only the submitted code matching the hash is accepted."""
    activation = make_activation(doctor_profile)

    assert activation.check_code(RAW_CODE) is True
    assert activation.check_code("ZZZZ-ZZZZ-ZZZZ") is False


@pytest.fixture
def hospital_admin_profile(hospital: Hospital) -> HospitalAdminProfile:
    """Return an administrator attached to the hospital."""
    user = User.objects.create_user(
        username="fictitious-hospital-admin",
        password="fictitious-password-for-tests",
        role=User.Role.HOSPITAL_ADMIN,
    )
    return HospitalAdminProfile.objects.create(user=user, hospital=hospital)


def test_code_requires_exactly_one_target(hospital: Hospital) -> None:
    """A code without a target is refused by the database."""
    with pytest.raises(IntegrityError), transaction.atomic():
        ActivationCode.objects.create(
            purpose=ActivationCode.Purpose.DOCTOR,
            code_hash="fictitious",
            expires_at=timezone.now() + timedelta(hours=1),
        )


def test_code_refuses_two_targets(
    doctor_profile: DoctorProfile, hospital_admin_profile: HospitalAdminProfile
) -> None:
    """A code cannot target both a doctor and an administrator."""
    with pytest.raises(IntegrityError), transaction.atomic():
        ActivationCode.objects.create(
            purpose=ActivationCode.Purpose.DOCTOR,
            doctor=doctor_profile,
            hospital_admin=hospital_admin_profile,
            code_hash="fictitious",
            expires_at=timezone.now() + timedelta(hours=1),
        )


def test_code_purpose_must_match_target(
    doctor_profile: DoctorProfile, hospital_admin_profile: HospitalAdminProfile
) -> None:
    """The declared purpose must match the stored target."""
    with pytest.raises(IntegrityError), transaction.atomic():
        ActivationCode.objects.create(
            purpose=ActivationCode.Purpose.HOSPITAL_ADMIN,
            doctor=doctor_profile,
            code_hash="fictitious",
            expires_at=timezone.now() + timedelta(hours=1),
        )


def test_admin_code_targets_its_administrator(
    hospital_admin_profile: HospitalAdminProfile,
) -> None:
    """An administrator code exposes its target user and hospital."""
    activation = ActivationCode.objects.create(
        purpose=ActivationCode.Purpose.HOSPITAL_ADMIN,
        hospital_admin=hospital_admin_profile,
        code_hash=make_password(RAW_CODE),
        expires_at=timezone.now() + timedelta(hours=1),
    )

    assert activation.target_profile == hospital_admin_profile
    assert activation.target_profile_id == hospital_admin_profile.pk
    assert activation.target_user == hospital_admin_profile.user
    assert activation.target_hospital == hospital_admin_profile.hospital
