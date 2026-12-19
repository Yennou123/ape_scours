"""URL routes for the accounts application."""

from __future__ import annotations

from django.urls import path

from apps.accounts.api import (
    AccountDeletionRequestView,
    CsrfTokenView,
    DeletionRequestDecisionView,
    DeletionRequestExecuteView,
    DeletionRequestListView,
    DeviceSessionDetailView,
    DeviceSessionListView,
    LoginView,
    LogoutView,
    MeView,
    PasskeyDeleteView,
    PasskeyListView,
    PasskeyLoginOptionsView,
    PasskeyLoginView,
    PasskeyOptionsView,
    PasskeyRegisterView,
    RecoveryCodeConsumeView,
    RecoveryCodesView,
    RecoveryCompleteView,
    RecoveryRequestDecisionView,
    RecoveryRequestListView,
    RecoveryRequestView,
    RegisterView,
    ResendVerificationView,
    TotpSetupView,
    TotpVerifyView,
    VerifyEmailView,
)

urlpatterns = [
    path("auth/csrf/", CsrfTokenView.as_view(), name="csrf"),
    path("auth/register/", RegisterView.as_view(), name="register"),
    path("auth/verify-email/", VerifyEmailView.as_view(), name="verify-email"),
    path(
        "auth/resend-verification/",
        ResendVerificationView.as_view(),
        name="resend-verification",
    ),
    path(
        "auth/recovery/request/",
        RecoveryRequestView.as_view(),
        name="recovery-request",
    ),
    path(
        "auth/recovery/complete/",
        RecoveryCompleteView.as_view(),
        name="recovery-complete",
    ),
    path(
        "auth/recovery/requests/",
        RecoveryRequestListView.as_view(),
        name="recovery-requests",
    ),
    path(
        "auth/recovery/requests/<int:pk>/decision/",
        RecoveryRequestDecisionView.as_view(),
        name="recovery-decision",
    ),
    path("auth/login/", LoginView.as_view(), name="login"),
    path("auth/logout/", LogoutView.as_view(), name="logout"),
    path("auth/me/", MeView.as_view(), name="me"),
    path(
        "patient/account-deletion/",
        AccountDeletionRequestView.as_view(),
        name="account-deletion",
    ),
    path(
        "super/deletion-requests/",
        DeletionRequestListView.as_view(),
        name="super-deletion-requests",
    ),
    path(
        "super/deletion-requests/<int:pk>/decision/",
        DeletionRequestDecisionView.as_view(),
        name="super-deletion-decision",
    ),
    path(
        "super/deletion-requests/<int:pk>/execute/",
        DeletionRequestExecuteView.as_view(),
        name="super-deletion-execute",
    ),
    path("auth/sessions/", DeviceSessionListView.as_view(), name="sessions"),
    path(
        "auth/sessions/<int:pk>/",
        DeviceSessionDetailView.as_view(),
        name="session-detail",
    ),
    path("auth/passkeys/", PasskeyListView.as_view(), name="passkeys"),
    path(
        "auth/passkeys/options/",
        PasskeyOptionsView.as_view(),
        name="passkey-register-options",
    ),
    path(
        "auth/passkeys/register/",
        PasskeyRegisterView.as_view(),
        name="passkey-register",
    ),
    path(
        "auth/passkeys/login/options/",
        PasskeyLoginOptionsView.as_view(),
        name="passkey-login-options",
    ),
    path("auth/passkeys/login/", PasskeyLoginView.as_view(), name="passkey-login"),
    path(
        "auth/passkeys/<str:credential_id>/",
        PasskeyDeleteView.as_view(),
        name="passkey-detail",
    ),
    path("auth/totp/setup/", TotpSetupView.as_view(), name="totp-setup"),
    path("auth/totp/verify/", TotpVerifyView.as_view(), name="totp-verify"),
    path("auth/recovery-codes/", RecoveryCodesView.as_view(), name="recovery-codes"),
    path(
        "auth/recovery-codes/consume/",
        RecoveryCodeConsumeView.as_view(),
        name="recovery-code-consume",
    ),
]
