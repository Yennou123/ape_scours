"""Custom user model with role-based access control."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.patients import crypto


class User(AbstractUser):
    """Application user. The role drives every access decision."""

    class Role(models.TextChoices):
        """Roles allowed on the platform."""

        PATIENT = "patient", _("Patient")
        DOCTOR = "doctor", _("Doctor")
        HOSPITAL_ADMIN = "hospital_admin", _("Hospital administrator")
        SUPER_ADMIN = "super_admin", _("Super administrator")

    role = models.CharField(
        _("role"),
        max_length=20,
        choices=Role.choices,
        default=Role.PATIENT,
        help_text=_("Role of the user on the platform."),
    )
    email_verified_at = models.DateTimeField(
        _("email verified at"),
        null=True,
        blank=True,
        editable=False,
    )

    def __str__(self) -> str:
        """Return the username and role for admin displays."""
        return f"{self.get_username()} ({self.get_role_display()})"


class TOTPDevice(models.Model):
    """Second factor shared secret, encrypted with the master key.

    The secret is never stored in clear and never journalised.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="totp_device",
        verbose_name=_("user"),
    )
    secret = models.TextField(_("encrypted secret"), editable=False)
    confirmed_at = models.DateTimeField(_("confirmed at"), null=True, blank=True)
    last_used_step = models.BigIntegerField(
        _("last used step"),
        null=True,
        blank=True,
        help_text=_("Prevents replaying the same one-time code."),
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        verbose_name = _("TOTP device")
        verbose_name_plural = _("TOTP devices")

    def __str__(self) -> str:
        """Return the owner, never the secret."""
        return f"TOTP device of user #{self.user_id}"

    @property
    def is_confirmed(self) -> bool:
        """Return whether the device completed its first verification."""
        return self.confirmed_at is not None

    def _aad(self) -> bytes:
        """Bind the ciphertext to its owner and field."""
        return crypto.build_aad("user", self.user_id, "totp_device", "secret")

    def set_secret(self, raw_secret: str) -> None:
        """Encrypt and store a new base32 secret."""
        self.secret = crypto.seal(
            crypto.master_key(),
            raw_secret.encode("ascii"),
            aad=self._aad(),
        )

    def get_secret(self) -> str:
        """Decrypt the base32 secret."""
        return crypto.unseal(
            crypto.master_key(),
            self.secret,
            aad=self._aad(),
        ).decode("ascii")


class RecoveryCode(models.Model):
    """One-time recovery code, stored as an Argon2 hash."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="recovery_codes",
        verbose_name=_("user"),
    )
    code_hash = models.CharField(_("code hash"), max_length=255)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    used_at = models.DateTimeField(_("used at"), null=True, blank=True)

    class Meta:
        ordering = ("id",)
        verbose_name = _("recovery code")
        verbose_name_plural = _("recovery codes")
        indexes = [
            models.Index(fields=["user", "used_at"], name="accounts_recovery_usable_idx"),
        ]

    def __str__(self) -> str:
        """Return the owner, never the code."""
        return f"recovery code #{self.pk} of user #{self.user_id}"


class WebAuthnCredential(models.Model):
    """Public half of a WebAuthn passkey.

    No biometric template is ever stored: the private key stays in the
    authenticator, the server only keeps the public key and the signature
    counter used to detect cloned keys.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="webauthn_credentials",
        verbose_name=_("user"),
    )
    credential_id = models.CharField(_("credential id"), max_length=255, unique=True)
    public_key = models.BinaryField(_("public key"), editable=False)
    sign_count = models.BigIntegerField(_("signature counter"), default=0)
    transports = models.CharField(_("transports"), max_length=255, blank=True)
    aaguid = models.CharField(_("authenticator AAGUID"), max_length=64, blank=True)
    label = models.CharField(_("label"), max_length=64, blank=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    last_used_at = models.DateTimeField(_("last used at"), null=True, blank=True)

    class Meta:
        ordering = ("id",)
        verbose_name = _("WebAuthn credential")
        verbose_name_plural = _("WebAuthn credentials")
        indexes = [
            models.Index(fields=["user", "created_at"], name="accounts_webauthn_user_idx"),
        ]

    def __str__(self) -> str:
        """Return the owner and label, never key material."""
        return f"passkey #{self.pk} of user #{self.user_id}"


class DeviceSession(models.Model):
    """A signed-in device, tracked without storing the session key itself.

    Only a SHA-256 hash of the session identifier is kept: a database leak
    does not hand out usable session cookies. A revoked row makes the
    middleware log the device out on its next request.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="device_sessions",
        verbose_name=_("user"),
    )
    session_key_hash = models.CharField(
        _("session key hash"),
        max_length=64,
        unique=True,
        editable=False,
    )
    user_agent = models.CharField(
        _("user agent"),
        max_length=255,
        blank=True,
        editable=False,
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    last_seen_at = models.DateTimeField(_("last seen at"), default=timezone.now)
    expires_at = models.DateTimeField(_("expires at"))
    revoked_at = models.DateTimeField(_("revoked at"), null=True, blank=True)

    class Meta:
        ordering = ("-last_seen_at",)
        verbose_name = _("device session")
        verbose_name_plural = _("device sessions")
        indexes = [
            models.Index(fields=["user", "revoked_at"], name="accounts_device_user_idx"),
        ]

    def __str__(self) -> str:
        """Return the owner and device, never the hash."""
        return f"device session #{self.pk} of user #{self.user_id}"
