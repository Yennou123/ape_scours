"""URL routes for the patients application."""

from __future__ import annotations

from django.urls import path

from apps.patients.api import (
    PatientEmergencyCardPdfView,
    PatientEmergencyCardView,
    PatientEntryDetailView,
    PatientEntryListCreateView,
    PatientExportPdfView,
    PatientExportView,
    PatientPhoneNotificationsView,
    PatientPhoneRequestCodeView,
    PatientPhoneVerifyView,
    PatientPhoneView,
    PatientSecretCodeVerifyView,
    PatientSecretCodeView,
)

urlpatterns = [
    path("patient/entries/", PatientEntryListCreateView.as_view(), name="patient-entries"),
    path(
        "patient/entries/<uuid:uid>/",
        PatientEntryDetailView.as_view(),
        name="patient-entry-detail",
    ),
    path(
        "patient/emergency-card/",
        PatientEmergencyCardView.as_view(),
        name="patient-emergency-card",
    ),
    path(
        "patient/emergency-card/pdf/",
        PatientEmergencyCardPdfView.as_view(),
        name="patient-emergency-card-pdf",
    ),
    path(
        "patient/secret-code/",
        PatientSecretCodeView.as_view(),
        name="patient-secret-code",
    ),
    path(
        "patient/secret-code/verify/",
        PatientSecretCodeVerifyView.as_view(),
        name="patient-secret-code-verify",
    ),
    path("patient/phone/", PatientPhoneView.as_view(), name="patient-phone"),
    path(
        "patient/phone/request-code/",
        PatientPhoneRequestCodeView.as_view(),
        name="patient-phone-request-code",
    ),
    path(
        "patient/phone/verify/",
        PatientPhoneVerifyView.as_view(),
        name="patient-phone-verify",
    ),
    path(
        "patient/phone/notifications/",
        PatientPhoneNotificationsView.as_view(),
        name="patient-phone-notifications",
    ),
    path("patient/export/", PatientExportView.as_view(), name="patient-export"),
    path(
        "patient/export/pdf/",
        PatientExportPdfView.as_view(),
        name="patient-export-pdf",
    ),
]
