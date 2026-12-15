"""URL routes for the hospitals application."""

from __future__ import annotations

from django.urls import path

from apps.hospitals.api import (
    ActivationView,
    HospitalAccessLogView,
    HospitalAdminCreateView,
    HospitalDoctorDeactivateView,
    HospitalDoctorListCreateView,
    HospitalEmergencyAlertsView,
    HospitalEmergencyThresholdView,
    HospitalListCreateView,
    HospitalStatusView,
)

urlpatterns = [
    path("hospitals/", HospitalListCreateView.as_view(), name="hospitals"),
    path("hospitals/<int:pk>/status/", HospitalStatusView.as_view(), name="hospital-status"),
    path(
        "hospitals/<int:pk>/admin/",
        HospitalAdminCreateView.as_view(),
        name="hospital-admin-create",
    ),
    path(
        "hospital/doctors/",
        HospitalDoctorListCreateView.as_view(),
        name="hospital-doctors",
    ),
    path(
        "hospital/doctors/<int:pk>/deactivate/",
        HospitalDoctorDeactivateView.as_view(),
        name="hospital-doctor-deactivate",
    ),
    path(
        "hospital/access-log/",
        HospitalAccessLogView.as_view(),
        name="hospital-access-log",
    ),
    path(
        "hospital/emergency-alerts/",
        HospitalEmergencyAlertsView.as_view(),
        name="hospital-emergency-alerts",
    ),
    path(
        "hospital/emergency-threshold/",
        HospitalEmergencyThresholdView.as_view(),
        name="hospital-emergency-threshold",
    ),
    path("activate/", ActivationView.as_view(), name="activate"),
]
