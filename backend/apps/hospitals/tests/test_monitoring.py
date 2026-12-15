"""Tests for hospital access monitoring (HOP-04) and alerts (HOP-05)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.access.models import EmergencyAccess
from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.audit.services import record_event
from apps.hospitals.models import (
    DEFAULT_EMERGENCY_ALERT_THRESHOLD,
    DoctorProfile,
    Hospital,
    HospitalAdminProfile,
)
from apps.patients.models import PatientProfile

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
LOG_URL = "hospital-access-log"
ALERTS_URL = "hospital-emergency-alerts"
THRESHOLD_URL = "hospital-emergency-threshold"


@pytest.fixture
def hospital() -> Hospital:
    """Return an active hospital."""
    return Hospital.objects.create(
        name="Fictitious Monitoring Hospital",
        status=Hospital.Status.ACTIVE,
    )


@pytest.fixture
def other_hospital() -> Hospital:
    """Return a second active hospital."""
    return Hospital.objects.create(
        name="Fictitious Monitoring Other Hospital",
        status=Hospital.Status.ACTIVE,
    )


@pytest.fixture
def hospital_admin(hospital: Hospital) -> User:
    """Return an administrator attached to the hospital."""
    user = User.objects.create_user(
        username="fictitious-monitoring-admin",
        password=PASSWORD,
        role=User.Role.HOSPITAL_ADMIN,
    )
    HospitalAdminProfile.objects.create(user=user, hospital=hospital)
    return user


@pytest.fixture
def other_hospital_admin(other_hospital: Hospital) -> User:
    """Return an administrator of the second hospital."""
    user = User.objects.create_user(
        username="fictitious-monitoring-other-admin",
        password=PASSWORD,
        role=User.Role.HOSPITAL_ADMIN,
    )
    HospitalAdminProfile.objects.create(user=user, hospital=other_hospital)
    return user


@pytest.fixture
def admin_client(client, hospital_admin: User):
    """Return a client logged in as the hospital administrator."""
    client.force_login(hospital_admin)
    return client


@pytest.fixture
def doctor(hospital: Hospital) -> DoctorProfile:
    """Return a doctor of the hospital."""
    user = User.objects.create_user(
        username="fictitious-monitoring-doctor",
        password=PASSWORD,
        role=User.Role.DOCTOR,
    )
    return DoctorProfile.objects.create(user=user, hospital=hospital)


@pytest.fixture
def colleague(hospital: Hospital) -> DoctorProfile:
    """Return a second doctor of the same hospital."""
    user = User.objects.create_user(
        username="fictitious-monitoring-colleague",
        password=PASSWORD,
        role=User.Role.DOCTOR,
    )
    return DoctorProfile.objects.create(user=user, hospital=hospital)


@pytest.fixture
def foreign_doctor(other_hospital: Hospital) -> DoctorProfile:
    """Return a doctor of another hospital."""
    user = User.objects.create_user(
        username="fictitious-monitoring-foreign-doctor",
        password=PASSWORD,
        role=User.Role.DOCTOR,
    )
    return DoctorProfile.objects.create(user=user, hospital=other_hospital)


@pytest.fixture
def patient() -> PatientProfile:
    """Return a patient profile, enough for access bookkeeping."""
    return PatientProfile.objects.create(
        user=User.objects.create_user(
            username="fictitious-monitoring-patient",
            password=PASSWORD,
            role=User.Role.PATIENT,
        ),
        wrapped_data_key="v1:fictitious",
    )


def log_event(doctor: DoctorProfile, action: str = "emergency.started") -> AuditLog:
    """Write a doctor event in the audit chain."""
    return record_event(
        doctor.user,
        action,
        target_type="patient",
        target_id="42",
    )


def make_access(
    doctor: DoctorProfile,
    patient: PatientProfile,
    *,
    hours_ago: int = 0,
) -> EmergencyAccess:
    """Insert a closed emergency access, optionally backdated."""
    access = EmergencyAccess.objects.create(
        doctor=doctor,
        patient=patient,
        reason=EmergencyAccess.Reason.UNCONSCIOUS,
        expires_at=timezone.now() + timedelta(minutes=60),
        ended_at=timezone.now(),
    )
    if hours_ago:
        EmergencyAccess.objects.filter(pk=access.pk).update(
            started_at=timezone.now() - timedelta(hours=hours_ago)
        )
    return access


def test_log_lists_only_the_hospitals_doctors(
    admin_client, hospital_admin, doctor, foreign_doctor
) -> None:
    """Events from other hospitals and other roles never appear."""
    log_event(doctor, "emergency.started")
    log_event(foreign_doctor, "emergency.started")
    record_event(
        hospital_admin,
        "hospital.doctors.list",
        target_type="hospital",
        target_id="1",
    )

    response = admin_client.get(reverse(LOG_URL))

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    entry = body["results"][0]
    assert entry["actor_id"] == doctor.user_id
    assert entry["action"] == "emergency.started"
    assert entry["target_type"] == "patient"
    assert "comment" not in entry
    assert "metadata" not in entry


def test_log_is_newest_first(admin_client, doctor) -> None:
    """The most recent event is returned first."""
    log_event(doctor, "doctor.share.read")
    log_event(doctor, "emergency.started")

    results = admin_client.get(reverse(LOG_URL)).json()["results"]

    assert [row["action"] for row in results] == [
        "emergency.started",
        "doctor.share.read",
    ]


def test_log_is_paginated(admin_client, doctor) -> None:
    """The log is paged and bounded."""
    for index in range(3):
        log_event(doctor, f"doctor.event.{index}")

    body = admin_client.get(reverse(LOG_URL), {"page_size": 2}).json()

    assert body["count"] == 3
    assert len(body["results"]) == 2
    assert body["next"] is not None


def test_log_reading_is_audited(admin_client, hospital_admin, hospital) -> None:
    """Consulting the log is journalled for the hospital."""
    admin_client.get(reverse(LOG_URL))

    entry = AuditLog.objects.get(action="hospital.access_log.read")
    assert entry.actor_id == hospital_admin.pk
    assert entry.target_id == str(hospital.pk)


def test_csv_export(admin_client, hospital_admin, hospital, doctor) -> None:
    """The export is a CSV attachment with the expected columns."""
    log_event(doctor)

    response = admin_client.get(reverse(LOG_URL), {"export": "csv"})

    assert response.status_code == 200
    assert "text/csv" in response["Content-Type"]
    assert response["Content-Disposition"] == (
        f'attachment; filename="access-log-{hospital.pk}.csv"'
    )
    lines = response.content.decode("utf-8").splitlines()
    assert lines[0] == ("created_at,actor_id,actor_role,action,target_type,target_id")
    assert str(doctor.user_id) in lines[1]
    assert "emergency.started" in lines[1]
    assert AuditLog.objects.filter(
        action="hospital.access_log.exported", actor_id=hospital_admin.pk
    ).exists()


def test_csv_export_neutralises_formulas(admin_client, doctor) -> None:
    """A cell starting with a formula marker is escaped."""
    log_event(doctor, action="=SUM(A1)")

    response = admin_client.get(reverse(LOG_URL), {"export": "csv"})

    assert "'=SUM(A1)" in response.content.decode("utf-8")


def test_log_is_reserved_to_the_owning_hospital(client, other_hospital_admin, doctor) -> None:
    """Another hospital's administrator sees an empty log."""
    log_event(doctor)
    client.force_login(other_hospital_admin)

    response = client.get(reverse(LOG_URL))

    assert response.status_code == 200
    assert response.json()["count"] == 0


def test_log_refuses_patients_doctors_and_super_admins(client, doctor, patient) -> None:
    """Only the hospital administrator may read the log."""
    super_admin = User.objects.create_user(
        username="fictitious-monitoring-super",
        password=PASSWORD,
        role=User.Role.SUPER_ADMIN,
    )

    client.force_login(patient.user)
    assert client.get(reverse(LOG_URL)).status_code == 403

    client.force_login(doctor.user)
    assert client.get(reverse(LOG_URL)).status_code == 403

    client.force_login(super_admin)
    assert client.get(reverse(LOG_URL)).status_code == 403

    client.logout()
    assert client.get(reverse(LOG_URL)).status_code in {401, 403}


def test_administrator_without_a_hospital_is_refused(client) -> None:
    """A role without a hospital profile gets no access."""
    orphan = User.objects.create_user(
        username="fictitious-monitoring-orphan",
        password=PASSWORD,
        role=User.Role.HOSPITAL_ADMIN,
    )
    client.force_login(orphan)

    assert client.get(reverse(LOG_URL)).status_code == 403
    assert client.get(reverse(ALERTS_URL)).status_code == 403


def test_default_threshold() -> None:
    """A new hospital starts with the documented default."""
    hospital = Hospital.objects.create(name="Fictitious Default Threshold")

    assert hospital.emergency_access_alert_threshold == (DEFAULT_EMERGENCY_ALERT_THRESHOLD)


def test_alerts_report_doctors_at_or_above_the_threshold(
    admin_client, hospital, doctor, colleague, patient
) -> None:
    """Counts over 24 hours drive the alert, without any patient detail."""
    for _ in range(DEFAULT_EMERGENCY_ALERT_THRESHOLD):
        make_access(doctor, patient)
    for _ in range(DEFAULT_EMERGENCY_ALERT_THRESHOLD - 1):
        make_access(colleague, patient)

    response = admin_client.get(reverse(ALERTS_URL))

    assert response.status_code == 200
    body = response.json()
    assert body["threshold"] == DEFAULT_EMERGENCY_ALERT_THRESHOLD
    assert body["window_hours"] == 24
    assert body["alerts"] == [
        {
            "doctor_id": doctor.pk,
            "username": doctor.user.get_username(),
            "count": DEFAULT_EMERGENCY_ALERT_THRESHOLD,
        }
    ]


def test_old_accesses_do_not_count(admin_client, hospital, doctor, patient) -> None:
    """Only accesses from the last 24 hours are counted."""
    for _ in range(DEFAULT_EMERGENCY_ALERT_THRESHOLD - 1):
        make_access(doctor, patient)
    make_access(doctor, patient, hours_ago=25)

    body = admin_client.get(reverse(ALERTS_URL)).json()

    assert body["alerts"] == []


def test_other_hospitals_doctors_are_not_counted(admin_client, foreign_doctor, patient) -> None:
    """A colleague from another hospital raises no local alert."""
    for _ in range(DEFAULT_EMERGENCY_ALERT_THRESHOLD + 1):
        make_access(foreign_doctor, patient)

    assert admin_client.get(reverse(ALERTS_URL)).json()["alerts"] == []


def test_alert_reading_is_audited(admin_client, hospital_admin, hospital) -> None:
    """Consulting the alerts is journalled."""
    admin_client.get(reverse(ALERTS_URL))

    entry = AuditLog.objects.get(action="hospital.emergency_alerts.read")
    assert entry.actor_id == hospital_admin.pk
    assert entry.target_id == str(hospital.pk)


def test_threshold_can_be_changed(admin_client, hospital_admin, hospital) -> None:
    """The administrator tunes the threshold; the change is audited."""
    response = admin_client.patch(
        reverse(THRESHOLD_URL),
        {"threshold": 3},
        content_type="application/json",
    )

    assert response.status_code == 200
    assert response.json() == {"threshold": 3}
    hospital.refresh_from_db()
    assert hospital.emergency_access_alert_threshold == 3
    entry = AuditLog.objects.get(action="hospital.threshold_changed")
    assert entry.actor_id == hospital_admin.pk
    assert entry.metadata == {"threshold": 3}


@pytest.mark.parametrize("threshold", [0, -1, 101, 500])
def test_threshold_out_of_range_is_refused(admin_client, hospital, threshold) -> None:
    """Only 1 to 100 is accepted, and nothing changes."""
    response = admin_client.patch(
        reverse(THRESHOLD_URL),
        {"threshold": threshold},
        content_type="application/json",
    )

    assert response.status_code == 400
    hospital.refresh_from_db()
    assert hospital.emergency_access_alert_threshold == (DEFAULT_EMERGENCY_ALERT_THRESHOLD)


def test_threshold_change_is_reserved_to_the_hospital_admin(client, doctor) -> None:
    """Doctors and anonymous callers cannot tune the threshold."""
    client.force_login(doctor.user)
    assert (
        client.patch(
            reverse(THRESHOLD_URL),
            {"threshold": 2},
            content_type="application/json",
        ).status_code
        == 403
    )

    client.logout()
    assert client.get(reverse(ALERTS_URL)).status_code in {401, 403}
