"""Hospital and doctor lifecycle.

A hospital administrator manages doctor accounts only: no role here grants
access to medical data. Every administrative action is journalised.
"""

from __future__ import annotations

import secrets
import string

from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.db import connection, transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.services import record_event
from apps.hospitals.models import ACTIVATION_CODE_TTL, ActivationCode, DoctorProfile, Hospital

ACTIVATION_CODE_ALPHABET = string.ascii_uppercase + string.digits
ACTIVATION_CODE_LENGTH = 12


class ActivationError(Exception):
    """Generic activation failure: it never reveals whether a code exists."""


class HospitalNotActive(Exception):
    """A hospital must be active to register or activate a doctor."""


def generate_activation_code() -> str:
    """Return a fresh activation code, formatted in three groups."""
    raw = "".join(secrets.choice(ACTIVATION_CODE_ALPHABET) for _ in range(ACTIVATION_CODE_LENGTH))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def normalize_activation_code(raw_code: str) -> str:
    """Normalise a submitted code: trimming and upper case."""
    return (raw_code or "").strip().upper()


@transaction.atomic
def create_hospital(actor: User, name: str) -> Hospital:
    """Register a hospital in the pending state.

    The change is rolled back when it cannot be journalised.
    """
    hospital = Hospital.objects.create(name=name.strip())
    record_event(actor, "hospital.created", target_type="hospital", target_id=hospital.pk)
    return hospital


@transaction.atomic
def set_hospital_status(actor: User, hospital: Hospital, status: str) -> Hospital:
    """Activate, suspend or park a hospital.

    The change is rolled back when it cannot be journalised.
    """
    if status not in Hospital.Status.values:
        raise ValueError("Unknown hospital status.")

    hospital.status = status
    hospital.save(update_fields=["status", "updated_at"])
    record_event(actor, f"hospital.{status}", target_type="hospital", target_id=hospital.pk)
    return hospital


@transaction.atomic
def register_doctor(
    actor: User,
    hospital: Hospital,
    *,
    username: str,
    email: str = "",
) -> tuple[DoctorProfile, str]:
    """Create an inactive doctor account and its one-time activation code.

    The raw code is returned once, to be handed over to the doctor: only its
    Argon2 hash is stored.
    """
    if not hospital.is_active:
        raise HospitalNotActive("The hospital is not active.")

    user = User(username=username, email=email, role=User.Role.DOCTOR, is_active=False)
    user.set_unusable_password()
    user.full_clean()
    user.save()

    profile = DoctorProfile.objects.create(user=user, hospital=hospital)

    raw_code = generate_activation_code()
    ActivationCode.objects.create(
        doctor=profile,
        code_hash=make_password(normalize_activation_code(raw_code)),
        created_by=actor,
        expires_at=timezone.now() + ACTIVATION_CODE_TTL,
    )

    record_event(actor, "doctor.registered", target_type="doctor", target_id=profile.pk)
    return profile, raw_code


@transaction.atomic
def activate_doctor(raw_code: str, password: str) -> DoctorProfile:
    """Consume an activation code and set the doctor's password."""
    code = normalize_activation_code(raw_code)
    if not code:
        raise ActivationError("Invalid activation code.")

    candidates = ActivationCode.objects.select_related(
        "doctor__user",
        "doctor__hospital",
    )
    if connection.features.has_select_for_update:
        # Prevents two simultaneous activations of the same code.
        candidates = candidates.select_for_update()

    matches = [
        candidate for candidate in candidates if candidate.is_usable and candidate.check_code(code)
    ]
    if not matches:
        raise ActivationError("Invalid activation code.")

    activation = matches[0]
    profile = activation.doctor

    if not profile.hospital.is_active:
        raise HospitalNotActive("The hospital is not active.")

    validate_password(password, profile.user)

    profile.user.set_password(password)
    profile.user.is_active = True
    profile.user.save(update_fields=["password", "is_active"])

    activation.used_at = timezone.now()
    activation.save(update_fields=["used_at"])

    record_event(profile.user, "doctor.activated", target_type="doctor", target_id=profile.pk)
    return profile


@transaction.atomic
def deactivate_doctor(actor: User, profile: DoctorProfile) -> None:
    """Disable a doctor immediately and invalidate every session."""
    user = profile.user
    user.is_active = False
    user.set_unusable_password()
    user.save(update_fields=["is_active", "password"])

    record_event(actor, "doctor.deactivated", target_type="doctor", target_id=profile.pk)
