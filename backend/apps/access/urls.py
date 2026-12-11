"""URL routes for the access application."""

from __future__ import annotations

from django.urls import path

from apps.access.api import PatientShareListCreateView, PatientShareRevokeView

urlpatterns = [
    path("patient/shares/", PatientShareListCreateView.as_view(), name="patient-shares"),
    path(
        "patient/shares/<int:pk>/revoke/",
        PatientShareRevokeView.as_view(),
        name="patient-share-revoke",
    ),
]
