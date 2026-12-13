"""URL routes for the accounts application."""

from __future__ import annotations

from django.urls import path

from apps.accounts.api import (
    RecoveryCodeConsumeView,
    RecoveryCodesView,
    TotpSetupView,
    TotpVerifyView,
)

urlpatterns = [
    path("auth/totp/setup/", TotpSetupView.as_view(), name="totp-setup"),
    path("auth/totp/verify/", TotpVerifyView.as_view(), name="totp-verify"),
    path("auth/recovery-codes/", RecoveryCodesView.as_view(), name="recovery-codes"),
    path(
        "auth/recovery-codes/consume/",
        RecoveryCodeConsumeView.as_view(),
        name="recovery-code-consume",
    ),
]
