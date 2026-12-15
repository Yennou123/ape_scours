"""URL routes for the super administrator supervision endpoints."""

from __future__ import annotations

from django.urls import path

from apps.audit.views import (
    SuperAuditLogView,
    SuperAuditVerifyView,
    SuperStatsView,
)

urlpatterns = [
    path("super/audit/", SuperAuditLogView.as_view(), name="super-audit"),
    path(
        "super/audit/verify/",
        SuperAuditVerifyView.as_view(),
        name="super-audit-verify",
    ),
    path("super/stats/", SuperStatsView.as_view(), name="super-stats"),
]
