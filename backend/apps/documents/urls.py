"""URL routes for encrypted patient documents."""

from __future__ import annotations

from django.urls import path

from apps.documents.api import (
    PatientDocumentDetailView,
    PatientDocumentListCreateView,
)

urlpatterns = [
    path(
        "patient/documents/",
        PatientDocumentListCreateView.as_view(),
        name="patient-documents",
    ),
    path(
        "patient/documents/<uuid:uid>/",
        PatientDocumentDetailView.as_view(),
        name="patient-document-detail",
    ),
]
