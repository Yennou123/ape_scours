"""URL routes for the access application."""

from __future__ import annotations

from django.urls import path

from apps.access.api import (
    DoctorAccessHistoryView,
    DoctorEmergencyAccessCloseView,
    DoctorEmergencyAccessCreateView,
    DoctorPatientEntriesView,
    DoctorShareRedeemView,
    PatientJournalView,
    PatientShareListCreateView,
    PatientShareRevokeView,
)

urlpatterns = [
    path("patient/shares/", PatientShareListCreateView.as_view(), name="patient-shares"),
    path(
        "patient/shares/<int:pk>/revoke/",
        PatientShareRevokeView.as_view(),
        name="patient-share-revoke",
    ),
    path("patient/journal/", PatientJournalView.as_view(), name="patient-journal"),
    path(
        "doctor/shares/redeem/",
        DoctorShareRedeemView.as_view(),
        name="doctor-share-redeem",
    ),
    path(
        "doctor/access-history/",
        DoctorAccessHistoryView.as_view(),
        name="doctor-access-history",
    ),
    path(
        "doctor/patients/<int:patient_id>/entries/",
        DoctorPatientEntriesView.as_view(),
        name="doctor-patient-entries",
    ),
    path(
        "doctor/emergency-access/",
        DoctorEmergencyAccessCreateView.as_view(),
        name="doctor-emergency-access",
    ),
    path(
        "doctor/emergency-access/<int:pk>/close/",
        DoctorEmergencyAccessCloseView.as_view(),
        name="doctor-emergency-access-close",
    ),
]
