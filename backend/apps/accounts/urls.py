"""URL routes for the accounts application."""

from __future__ import annotations

from django.urls import path

from apps.accounts.api import (
    CsrfTokenView,
    LoginView,
    LogoutView,
    MeView,
    RecoveryCodeConsumeView,
    RecoveryCodesView,
    TotpSetupView,
    TotpVerifyView,
)

urlpatterns = [
    path("auth/csrf/", CsrfTokenView.as_view(), name="csrf"),
    path("auth/login/", LoginView.as_view(), name="login"),
    path("auth/logout/", LogoutView.as_view(), name="logout"),
    path("auth/me/", MeView.as_view(), name="me"),
    path("auth/totp/setup/", TotpSetupView.as_view(), name="totp-setup"),
    path("auth/totp/verify/", TotpVerifyView.as_view(), name="totp-verify"),
    path("auth/recovery-codes/", RecoveryCodesView.as_view(), name="recovery-codes"),
    path(
        "auth/recovery-codes/consume/",
        RecoveryCodeConsumeView.as_view(),
        name="recovery-code-consume",
    ),
]
