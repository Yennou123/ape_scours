"""Tests for the account notification language and localized account emails."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext

from apps.accounts.language import (
    DEFAULT_LANGUAGE,
    language_for,
    language_from_header,
)
from apps.accounts.models import User
from apps.accounts.recovery import request_recovery
from apps.accounts.registration import register_patient, send_verification_email

pytestmark = pytest.mark.django_db

PASSWORD = "Quartz-Lantern-42!"
EMAIL = "fictitious-language@example.test"
OTHER_EMAIL = "fictitious-language-other@example.test"
ME_URL = "me"

ARABIC_OTP_MSGID = (
    "Your APE-scours verification code is %(code)s. It expires in 10 minutes. Never share it."
)


@pytest.fixture(autouse=True)
def local_email(settings) -> None:
    """Send mail to memory and start with an empty outbox."""
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    mail.outbox.clear()


def make_patient(email: str = EMAIL, **extra) -> User:
    """Return a persisted patient with an optional language."""
    return User.objects.create_user(
        username=email,
        email=email,
        password=PASSWORD,
        role=User.Role.PATIENT,
        **extra,
    )


def test_new_account_defaults_to_french() -> None:
    """An account without an explicit choice receives French notices."""
    user = make_patient()

    assert user.language == User.Language.FRENCH
    assert DEFAULT_LANGUAGE == "fr"


def test_me_exposes_and_updates_the_notification_language(client) -> None:
    """The account endpoint stores the language chosen by the caller."""
    patient = make_patient()
    client.force_login(patient)

    assert client.get(reverse(ME_URL)).json()["language"] == "fr"

    response = client.patch(
        reverse(ME_URL),
        {"language": "ar"},
        content_type="application/json",
    )

    assert response.status_code == 200
    assert response.json()["language"] == "ar"
    patient.refresh_from_db()
    assert patient.language == User.Language.ARABIC
    assert client.get(reverse(ME_URL)).json()["language"] == "ar"


def test_me_refuses_an_unknown_language(client) -> None:
    """Only the supported languages can be stored."""
    patient = make_patient()
    client.force_login(patient)

    response = client.patch(
        reverse(ME_URL),
        {"language": "en"},
        content_type="application/json",
    )

    assert response.status_code == 400
    patient.refresh_from_db()
    assert patient.language == User.Language.FRENCH


def test_language_update_requires_authentication(client) -> None:
    """An anonymous caller can never change a language."""
    response = client.patch(
        reverse(ME_URL),
        {"language": "ar"},
        content_type="application/json",
    )

    assert response.status_code in {401, 403}


def test_language_update_only_touches_the_caller(client) -> None:
    """Updating one account leaves every other account unchanged."""
    patient = make_patient()
    other = make_patient(OTHER_EMAIL)
    client.force_login(patient)

    client.patch(reverse(ME_URL), {"language": "ar"}, content_type="application/json")

    patient.refresh_from_db()
    other.refresh_from_db()
    assert patient.language == User.Language.ARABIC
    assert other.language == User.Language.FRENCH


def test_doctor_can_store_their_own_language(client) -> None:
    """Any signed-in role may store a preference on its own account."""
    doctor = User.objects.create_user(
        username="fictitious-language-doctor",
        password=PASSWORD,
        role=User.Role.DOCTOR,
    )
    client.force_login(doctor)

    response = client.patch(
        reverse(ME_URL),
        {"language": "ar"},
        content_type="application/json",
    )

    assert response.status_code == 200
    doctor.refresh_from_db()
    assert doctor.language == User.Language.ARABIC


def test_unknown_stored_language_falls_back_to_french() -> None:
    """A corrupted or legacy value never prevents rendering."""
    assert language_for(SimpleNamespace(language="de")) == "fr"
    assert language_for(SimpleNamespace()) == "fr"
    assert language_for(SimpleNamespace(language="ar")) == "ar"


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, "fr"),
        ("", "fr"),
        ("ar", "ar"),
        ("ar-MA,fr;q=0.8", "ar"),
        ("fr;q=0.5,ar;q=0.9", "ar"),
        ("ar;q=0", "fr"),
        ("de-DE,en;q=0.8", "fr"),
        ("*", "fr"),
    ],
)
def test_language_from_header(header: str | None, expected: str) -> None:
    """Accept-Language selects a supported language with French as fallback."""
    assert language_from_header(header) == expected


def test_anonymous_api_errors_follow_accept_language(client) -> None:
    """A visitor browsing in Arabic receives Arabic API errors."""
    response = client.post(
        reverse("login"),
        {"username": "fictitious-unknown-account", "password": "wrong-fictitious-password"},
        content_type="application/json",
        HTTP_ACCEPT_LANGUAGE="ar-MA,ar;q=0.9,fr;q=0.5",
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "بيانات الدخول غير صالحة."}


def test_anonymous_api_errors_default_to_french(client) -> None:
    """Without a usable header, API errors stay in French."""
    response = client.post(
        reverse("login"),
        {"username": "fictitious-unknown-account", "password": "wrong-fictitious-password"},
        content_type="application/json",
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Identifiants invalides."}


def test_authenticated_api_errors_follow_the_account_language(client) -> None:
    """The account language wins over the request header."""
    patient = make_patient(language=User.Language.ARABIC)
    client.force_login(patient)

    response = client.post(
        reverse("patient-secret-code"),
        {"code": "abc"},
        content_type="application/json",
        HTTP_ACCEPT_LANGUAGE="fr",
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "الرمز السري غير صالح."}


def test_french_account_keeps_french_errors_despite_arabic_header(client) -> None:
    """An Arabic header never overrides a French account preference."""
    patient = make_patient(language=User.Language.FRENCH)
    client.force_login(patient)

    response = client.post(
        reverse("patient-secret-code"),
        {"code": "abc"},
        content_type="application/json",
        HTTP_ACCEPT_LANGUAGE="ar",
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "Le code secret est invalide."}


def test_request_language_does_not_leak_between_requests(client) -> None:
    """Signing out restores the anonymous language selection."""
    patient = make_patient(language=User.Language.ARABIC)
    client.force_login(patient)
    assert client.get(reverse(ME_URL)).status_code == 200
    client.logout()

    response = client.post(
        reverse("login"),
        {"username": patient.get_username(), "password": "wrong-fictitious-password"},
        content_type="application/json",
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Identifiants invalides."}


def test_project_catalogs_are_loaded_in_french_and_arabic() -> None:
    """The compiled catalogs translate backend notices."""
    with translation.override("fr"):
        assert "code de vérification" in gettext(ARABIC_OTP_MSGID)
    with translation.override("ar"):
        assert "رمز التحقق" in gettext(ARABIC_OTP_MSGID)


def test_verification_email_uses_the_account_language() -> None:
    """An Arabic account receives its activation email in Arabic."""
    patient = make_patient(language=User.Language.ARABIC)

    send_verification_email(patient)

    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == [EMAIL]
    assert mail.outbox[0].subject == "فعّل حسابك على APE-scours"
    assert "verify-email?token=" in mail.outbox[0].body
    assert "Open this link" not in mail.outbox[0].body


def test_duplicate_registration_notice_uses_the_account_language() -> None:
    """The real owner is warned in Arabic when a duplicate is attempted."""
    make_patient(language=User.Language.ARABIC, email_verified_at=timezone.now())

    assert register_patient(EMAIL, PASSWORD) is None

    assert len(mail.outbox) == 1
    assert mail.outbox[0].subject == "محاولة تسجيل على APE-scours"
    assert "حاول شخص" in mail.outbox[0].body


def test_recovery_request_email_uses_the_account_language() -> None:
    """An Arabic account receives its recovery notice in Arabic."""
    make_patient(language=User.Language.ARABIC, email_verified_at=timezone.now())

    request = request_recovery(EMAIL)

    assert request is not None
    assert len(mail.outbox) == 1
    assert mail.outbox[0].subject == "طلب استعادة حساب APE-scours"
    assert request.reference in mail.outbox[0].body
    assert "Une demande de récupération" not in mail.outbox[0].body
