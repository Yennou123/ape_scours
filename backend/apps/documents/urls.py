"""URL routes for encrypted patient documents."""

from __future__ import annotations

from django.urls import path

from apps.documents.api import (
    DoctorDocumentDetailView,
    DoctorPatientDocumentsView,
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
    path(
        "doctor/patients/<int:patient_id>/documents/",
        DoctorPatientDocumentsView.as_view(),
        name="doctor-patient-documents",
    ),
    path(
        "doctor/patients/<int:patient_id>/documents/<uuid:uid>/",
        DoctorDocumentDetailView.as_view(),
        name="doctor-patient-document-detail",
    ),
]
