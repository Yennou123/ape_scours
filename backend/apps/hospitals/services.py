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
from django.db.models import Count
from django.utils import timezone

from apps.accounts.models import DeviceSession, User
from apps.audit.services import record_event
from apps.hospitals.models import (
    ACTIVATION_CODE_TTL,
    EMERGENCY_ALERT_WINDOW,
    MAX_EMERGENCY_ALERT_THRESHOLD,
    ActivationCode,
    DoctorProfile,
    Hospital,
    HospitalAdminProfile,
)

ACTIVATION_CODE_ALPHABET = string.ascii_uppercase + string.digits
ACTIVATION_CODE_LENGTH = 12


class ActivationError(Exception):
    """Generic activation failure: it never reveals whether a code exists."""


class HospitalNotActive(Exception):
    """A hospital must be active to register or activate an account."""


def generate_activation_code() -> str:
    """Return a fresh activation code, formatted in three groups."""
    raw = "".join(secrets.choice(ACTIVATION_CODE_ALPHABET) for _ in range(ACTIVATION_CODE_LENGTH))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def normalize_activation_code(raw_code: str) -> str:
    """Normalise a submitted code: trimming and upper case."""
    return (raw_code or "").strip().upper()


def _issue_code(actor: User, profile, purpose: str) -> str:
    """Hash and store a fresh code for a profile awaiting activation."""
    raw_code = generate_activation_code()
    ActivationCode.objects.create(
        purpose=purpose,
        doctor=profile if purpose == ActivationCode.Purpose.DOCTOR else None,
        hospital_admin=profile if purpose == ActivationCode.Purpose.HOSPITAL_ADMIN else None,
        code_hash=make_password(normalize_activation_code(raw_code)),
        created_by=actor,
        expires_at=timezone.now() + ACTIVATION_CODE_TTL,
    )
    return raw_code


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
    raw_code = _issue_code(actor, profile, ActivationCode.Purpose.DOCTOR)

    record_event(actor, "doctor.registered", target_type="doctor", target_id=profile.pk)
    return profile, raw_code


@transaction.atomic
def register_hospital_admin(
    actor: User,
    hospital: Hospital,
    *,
    username: str,
    email: str = "",
) -> tuple[HospitalAdminProfile, str]:
    """Create an inactive hospital administrator and its activation code."""
    if not hospital.is_active:
        raise HospitalNotActive("The hospital is not active.")

    user = User(username=username, email=email, role=User.Role.HOSPITAL_ADMIN, is_active=False)
    user.set_unusable_password()
    user.full_clean()
    user.save()

    profile = HospitalAdminProfile.objects.create(user=user, hospital=hospital)
    raw_code = _issue_code(actor, profile, ActivationCode.Purpose.HOSPITAL_ADMIN)

    record_event(
        actor,
        "hospital_admin.registered",
        target_type="hospital_admin",
        target_id=profile.pk,
    )
    return profile, raw_code


def _consume_activation(raw_code: str) -> ActivationCode:
    """Return the usable activation code matching the submission.

    The comparison is done with Argon2, so the lookup is a scan; a mismatch is
    reported generically.
    """
    code = normalize_activation_code(raw_code)
    if not code:
        raise ActivationError("Invalid activation code.")

    candidates = ActivationCode.objects.all()
    if connection.features.has_select_for_update:
        # Prevents two simultaneous activations of the same code. Joining the
        # nullable targets would be rejected by PostgreSQL, so only the code
        # rows are locked.
        candidates = candidates.select_for_update()

    for candidate in candidates:
        if candidate.is_usable and candidate.check_code(code):
            return candidate

    raise ActivationError("Invalid activation code.")


def _activate(activation: ActivationCode, password: str) -> None:
    """Set the password, enable the account and consume the code."""
    user = activation.target_user

    if not activation.target_hospital.is_active:
        raise HospitalNotActive("The hospital is not active.")

    validate_password(password, user)

    user.set_password(password)
    user.is_active = True
    user.save(update_fields=["password", "is_active"])

    activation.used_at = timezone.now()
    activation.save(update_fields=["used_at"])

    record_event(
        user,
        f"{activation.purpose}.activated",
        target_type=activation.purpose,
        target_id=activation.target_profile_id,
    )


@transaction.atomic
def activate_doctor(raw_code: str, password: str) -> DoctorProfile:
    """Consume a doctor activation code and set the doctor's password."""
    activation = _consume_activation(raw_code)
    if activation.purpose != ActivationCode.Purpose.DOCTOR:
        raise ActivationError("Invalid activation code.")

    _activate(activation, password)
    return activation.doctor


@transaction.atomic
def activate_hospital_admin(raw_code: str, password: str) -> HospitalAdminProfile:
    """Consume a hospital administrator activation code."""
    activation = _consume_activation(raw_code)
    if activation.purpose != ActivationCode.Purpose.HOSPITAL_ADMIN:
        raise ActivationError("Invalid activation code.")

    _activate(activation, password)
    return activation.hospital_admin


@transaction.atomic
def activate_account(raw_code: str, password: str) -> str:
    """Activate whichever account the code belongs to.

    Returns the activated role, without revealing anything on failure.
    """
    activation = _consume_activation(raw_code)
    _activate(activation, password)
    return activation.purpose


@transaction.atomic
def deactivate_doctor(actor: User, profile: DoctorProfile) -> None:
    """Disable a doctor immediately and invalidate every session."""
    user = profile.user
    user.is_active = False
    user.set_unusable_password()
    user.save(update_fields=["is_active", "password"])

    DeviceSession.objects.filter(
        user=user,
        revoked_at__isnull=True,
    ).update(revoked_at=timezone.now())

    record_event(actor, "doctor.deactivated", target_type="doctor", target_id=profile.pk)


def emergency_access_alerts(hospital: Hospital) -> list[dict[str, object]]:
    """Return doctors whose emergency accesses reach the alert threshold.

    Only counts are exposed: the administrator never sees a patient, a reason
    or any medical datum.
    """
    from apps.access.models import EmergencyAccess  # local: keep app layers apart

    since = timezone.now() - EMERGENCY_ALERT_WINDOW
    counts = (
        EmergencyAccess.objects.filter(
            doctor__hospital=hospital,
            started_at__gte=since,
        )
        .values("doctor_id")
        .annotate(total=Count("id"))
        .order_by("-total", "doctor_id")
    )
    profiles = {
        profile.pk: profile
        for profile in DoctorProfile.objects.filter(
            pk__in=[row["doctor_id"] for row in counts]
        ).select_related("user")
    }

    alerts: list[dict[str, object]] = []
    for row in counts:
        if row["total"] < hospital.emergency_access_alert_threshold:
            continue
        profile = profiles.get(row["doctor_id"])
        if profile is None:
            continue
        alerts.append(
            {
                "doctor_id": profile.pk,
                "username": profile.user.get_username(),
                "count": row["total"],
            }
        )
    return alerts


@transaction.atomic
def set_emergency_alert_threshold(
    actor: User,
    hospital: Hospital,
    threshold: int,
) -> Hospital:
    """Change the alert threshold and journalise the decision."""
    if not 1 <= threshold <= MAX_EMERGENCY_ALERT_THRESHOLD:
        raise ValueError("Threshold out of range.")

    hospital.emergency_access_alert_threshold = threshold
    hospital.save(update_fields=["emergency_access_alert_threshold", "updated_at"])
    record_event(
        actor,
        "hospital.threshold_changed",
        target_type="hospital",
        target_id=hospital.pk,
        metadata={"threshold": threshold},
    )
    return hospital
