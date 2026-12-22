"""Tests for the doctor share and emergency endpoints."""

from __future__ import annotations

from datetime import timedelta

import pytest
from apps.access.models import EmergencyAccess, ShareGrant
from apps.access.services import create_share_grant, revoke_share_grant
from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.hospitals.models import DoctorProfile, Hospital
from apps.patients.models import MedicalEntry
from apps.patients.services import add_entry, get_or_create_card, get_or_create_profile
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
ALLERGY = {"substance": "fictitious-peanut", "severity": "moderate"}
HISTORY = {"note": "fictitious-history"}


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh throttle counter."""
    cache.clear()


@pytest.fixture
def patient():
    """Return a patient profile holding one emergency and one private entry."""
    user = User.objects.create_user(
        username="fictitious-doctor-api-patient",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    profile = get_or_create_profile(user)
    add_entry(
        profile,
        MedicalEntry.EntryType.ALLERGY,
        ALLERGY,
        include_in_emergency=True,
    )
    add_entry(profile, MedicalEntry.EntryType.HISTORY, HISTORY)
    get_or_create_card(profile)
    return profile


@pytest.fixture
def doctor_client(client, doctor: DoctorProfile):
    """Return a client logged in as the first doctor."""
    client.force_login(doctor.user)
    return client


def grant_code(patient, doctor: DoctorProfile | None = None):
    """Create a share for the patient and return it with its code."""
    from apps.access.services import redeem_share_grant

    grant, raw_code = create_share_grant(patient, scope=ShareGrant.Scope.READ)
    if doctor is not None:
        redeem_share_grant(raw_code, doctor)
    return grant, raw_code


def test_redeem_binds_the_share(doctor_client, doctor: DoctorProfile, patient) -> None:
    """A doctor redeems the code and learns which file they may open."""
    _, raw_code = grant_code(patient)

    response = doctor_client.post(
        reverse("doctor-share-redeem"),
        data={"code": raw_code},
        content_type="application/json",
    )

    assert response.status_code == 200
    assert response.json()["patient"] == patient.pk
    assert response.json()["scope"] == ShareGrant.Scope.READ
    assert AuditLog.objects.filter(action="share.redeemed").exists()


def test_redeem_unknown_code_is_generic(doctor_client) -> None:
    """An unknown code is refused without revealing anything."""
    response = doctor_client.post(
        reverse("doctor-share-redeem"),
        data={"code": "ZZZZ-ZZZZ-ZZZZ"},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Code de partage invalide ou expiré."


def test_share_reads_the_whole_file(doctor_client, doctor: DoctorProfile, patient) -> None:
    """An active share exposes every entry, decrypted."""
    grant_code(patient, doctor)

    response = doctor_client.get(
        reverse("doctor-patient-entries", kwargs={"patient_id": patient.pk})
    )

    assert response.status_code == 200
    payloads = [entry["payload"] for entry in response.json()]
    assert ALLERGY in payloads
    assert HISTORY in payloads
    assert AuditLog.objects.filter(action="doctor.share.read").exists()


def test_read_without_authorisation_is_not_found(doctor_client, patient) -> None:
    """No share and no emergency access means no file."""
    response = doctor_client.get(
        reverse("doctor-patient-entries", kwargs={"patient_id": patient.pk})
    )

    assert response.status_code == 404
    assert "fictitious-peanut" not in response.content.decode()
    assert AuditLog.objects.filter(action="doctor.access.denied").exists()


def test_another_doctor_cannot_read_a_bound_share(
    doctor_client, doctor: DoctorProfile, other_doctor: DoctorProfile, patient
) -> None:
    """The share binds to the doctor who redeemed it."""
    grant_code(patient, other_doctor)

    response = doctor_client.get(
        reverse("doctor-patient-entries", kwargs={"patient_id": patient.pk})
    )

    assert response.status_code == 404


def test_revoked_share_blocks_the_read(doctor_client, doctor: DoctorProfile, patient) -> None:
    """Revocation cuts access immediately."""
    grant, _ = grant_code(patient, doctor)
    revoke_share_grant(patient.user, grant)

    response = doctor_client.get(
        reverse("doctor-patient-entries", kwargs={"patient_id": patient.pk})
    )

    assert response.status_code == 404


def test_emergency_access_is_opened_from_the_card(
    doctor_client, doctor: DoctorProfile, patient
) -> None:
    """A card token and a reason open a sixty-minute access."""
    card = get_or_create_card(patient)

    response = doctor_client.post(
        reverse("doctor-emergency-access"),
        data={
            "card_token": card.token,
            "reason": EmergencyAccess.Reason.UNCONSCIOUS,
            "comment": "fictitious justification",
        },
        content_type="application/json",
    )

    assert response.status_code == 201
    body = response.json()
    assert body["patient"] == patient.pk
    access = EmergencyAccess.objects.get(pk=body["id"])
    assert access.doctor_id == doctor.pk
    assert access.expires_at <= timezone.now() + timedelta(minutes=60)
    assert AuditLog.objects.filter(action="emergency.started").exists()


def test_emergency_sheet_only_contains_emergency_entries(
    doctor_client, doctor: DoctorProfile, patient
) -> None:
    """Break-glass access is restricted to the emergency sheet, read-only."""
    doctor_client.post(
        reverse("doctor-emergency-access"),
        data={
            "card_token": get_or_create_card(patient).token,
            "reason": EmergencyAccess.Reason.ACCIDENT,
        },
        content_type="application/json",
    )

    url = reverse("doctor-patient-entries", kwargs={"patient_id": patient.pk})
    response = doctor_client.get(url)

    assert response.status_code == 200
    entries = response.json()
    assert len(entries) == 1
    assert entries[0]["payload"] == ALLERGY
    assert entries[0]["include_in_emergency"] is True
    assert "fictitious-history" not in response.content.decode()
    assert AuditLog.objects.filter(action="doctor.emergency.read").exists()

    assert doctor_client.patch(url, data={}, content_type="application/json").status_code == 405


def test_emergency_read_stops_after_close(doctor_client, doctor: DoctorProfile, patient) -> None:
    """Closing the access removes the file immediately."""
    created = doctor_client.post(
        reverse("doctor-emergency-access"),
        data={
            "card_token": get_or_create_card(patient).token,
            "reason": EmergencyAccess.Reason.ACCIDENT,
        },
        content_type="application/json",
    )
    access_id = created.json()["id"]

    closed = doctor_client.post(reverse("doctor-emergency-access-close", kwargs={"pk": access_id}))
    response = doctor_client.get(
        reverse("doctor-patient-entries", kwargs={"patient_id": patient.pk})
    )

    assert closed.status_code == 200
    assert response.status_code == 404
    assert AuditLog.objects.filter(action="emergency.ended").exists()


def test_another_doctor_cannot_close_the_access(
    doctor_client, other_doctor: DoctorProfile, patient
) -> None:
    """An access belongs to the doctor who opened it."""
    created = doctor_client.post(
        reverse("doctor-emergency-access"),
        data={
            "card_token": get_or_create_card(patient).token,
            "reason": EmergencyAccess.Reason.UNCONSCIOUS,
        },
        content_type="application/json",
    )
    access_id = created.json()["id"]

    client = doctor_client.__class__()
    client.force_login(other_doctor.user)
    response = client.post(reverse("doctor-emergency-access-close", kwargs={"pk": access_id}))

    assert response.status_code == 404
    access = EmergencyAccess.objects.get(pk=access_id)
    assert access.ended_at is None


def test_unknown_card_is_refused(doctor_client) -> None:
    """An unknown token is a generic validation error."""
    response = doctor_client.post(
        reverse("doctor-emergency-access"),
        data={"card_token": "unknown-token", "reason": EmergencyAccess.Reason.OTHER},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert EmergencyAccess.objects.count() == 0


def test_duplicate_emergency_access_is_refused(doctor_client, patient) -> None:
    """Two simultaneous accesses by the same doctor are refused."""
    payload = {
        "card_token": get_or_create_card(patient).token,
        "reason": EmergencyAccess.Reason.UNCONSCIOUS,
    }
    doctor_client.post(
        reverse("doctor-emergency-access"), data=payload, content_type="application/json"
    )

    response = doctor_client.post(
        reverse("doctor-emergency-access"), data=payload, content_type="application/json"
    )

    assert response.status_code == 400
    assert EmergencyAccess.objects.count() == 1


def test_suspended_hospital_blocks_every_access(
    doctor_client, doctor: DoctorProfile, patient
) -> None:
    """A doctor of a suspended hospital can no longer act."""
    doctor.hospital.status = Hospital.Status.SUSPENDED
    doctor.hospital.save(update_fields=["status"])

    assert (
        doctor_client.get(
            reverse("doctor-patient-entries", kwargs={"patient_id": patient.pk})
        ).status_code
        == 403
    )
    assert (
        doctor_client.post(
            reverse("doctor-emergency-access"),
            data={"card_token": "x", "reason": EmergencyAccess.Reason.OTHER},
            content_type="application/json",
        ).status_code
        == 403
    )


def test_patient_cannot_use_doctor_endpoints(client, patient) -> None:
    """Patient endpoints and doctor endpoints stay separate."""
    client.force_login(patient.user)

    assert (
        client.get(reverse("doctor-patient-entries", kwargs={"patient_id": patient.pk})).status_code
        == 403
    )
    assert (
        client.post(
            reverse("doctor-share-redeem"),
            data={"code": "ZZZZ-ZZZZ-ZZZZ"},
            content_type="application/json",
        ).status_code
        == 403
    )


def test_anonymous_is_refused(client) -> None:
    """Unauthenticated requests are refused."""
    response = client.post(
        reverse("doctor-share-redeem"),
        data={"code": "ZZZZ-ZZZZ-ZZZZ"},
        content_type="application/json",
    )

    assert response.status_code in {401, 403}


def test_audit_failure_prevents_decryption(
    doctor_client, doctor: DoctorProfile, patient, monkeypatch
) -> None:
    """When the access cannot be journalised, no payload is returned."""
    grant_code(patient, doctor)
    monkeypatch.setattr("apps.audit.api.record_event", explode)

    response = doctor_client.get(
        reverse("doctor-patient-entries", kwargs={"patient_id": patient.pk})
    )

    assert response.status_code == 503
    assert "fictitious-peanut" not in response.content.decode()


def test_share_redeem_is_rate_limited(doctor_client) -> None:
    """Repeated guesses are throttled."""
    url = reverse("doctor-share-redeem")
    statuses = [
        doctor_client.post(
            url,
            data={"code": "ZZZZ-ZZZZ-ZZZZ"},
            content_type="application/json",
        ).status_code
        for _ in range(11)
    ]

    assert statuses[:10] == [400] * 10
    assert statuses[10] == 429


def explode(*args, **kwargs) -> None:
    """Stand-in for a failing audit write."""
    raise RuntimeError("audit store unavailable")
