"""URL declarations for APE-scours."""

from __future__ import annotations

from django.contrib import admin
from django.urls import include, path

from config.views import health

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health/", health, name="health"),
    path("api/", include("apps.accounts.urls")),
    path("api/", include("apps.patients.urls")),
    path("api/", include("apps.access.urls")),
    path("api/", include("apps.hospitals.urls")),
    path("api/", include("apps.audit.urls")),
    path("api/", include("apps.documents.urls")),
]
