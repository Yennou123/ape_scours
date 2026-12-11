"""URL routes for the hospitals application."""

from __future__ import annotations

from django.urls import path

from apps.hospitals.api import (
    HospitalDoctorDeactivateView,
    HospitalDoctorListCreateView,
    HospitalListCreateView,
    HospitalStatusView,
)

urlpatterns = [
    path("hospitals/", HospitalListCreateView.as_view(), name="hospitals"),
    path("hospitals/<int:pk>/status/", HospitalStatusView.as_view(), name="hospital-status"),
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
]
