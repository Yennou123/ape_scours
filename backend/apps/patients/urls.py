"""URL routes for the patients application."""

from __future__ import annotations

from django.urls import path

from apps.patients.api import PatientEntryDetailView, PatientEntryListCreateView

urlpatterns = [
    path("patient/entries/", PatientEntryListCreateView.as_view(), name="patient-entries"),
    path(
        "patient/entries/<uuid:uid>/",
        PatientEntryDetailView.as_view(),
        name="patient-entry-detail",
    ),
]
