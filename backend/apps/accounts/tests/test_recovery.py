"""Tests for lost-everything account recovery (AUTH-05)."""

from __future__ import annotations

import re
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from django.core import mail, signing
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import (
    AccountRecoveryRequest,
    DeviceSession,
    RecoveryCode,
    User,
)
from apps.accounts.recovery import (
    RECOVERY_TOKEN_MAX_AGE,
    RECOVERY_TOKEN_SALT,
    make_recovery_token,
)
from apps.accounts.services import hash_session_key
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db

EMAIL = "fictitious-recovery@example.test"
PASSWORD = "Quartz-Lantern-42!"
NEW_PASSWORD = "Velvet-Compass-84!"
ADMIN_NAME = "fictitious-super-admin"


@pytest.fixture(autouse=True)
def local_email(settings) -> None:
    """Send mail to memory and start with an empty outbox."""
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    mail.outbox.clear()


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    """Each test starts with a fresh throttle counter."""
    cache.clear()


@pytest.fixture
def patient() -> User:
    """Return an active, verified patient."""
    return User.objects.create_user(
        username=EMAIL,
        email=EMAIL,
        password=PASSWORD,
        role=User.Role.PATIENT,
        email_verified_at=timezone.now(),
    )


@pytest.fixture
def super_admin() -> User:
    """Return a super administrator."""
    return User.objects.create_user(
        username=ADMIN_NAME,
        password=PASSWORD,
        role=User.Role.SUPER_ADMIN,
    )


@pytest.fixture
def admin_client(client, super_admin: User):
    """Return a client logged in as the super administrator."""
    client.force_login(super_admin)
    return client


def request_recovery(client, email: str = EMAIL):
    """File a recovery request."""
    return client.post(
        reverse("recovery-request"),
        {"email": email},
        content_type="application/json",
    )


def complete(client, token: str, password: str = NEW_PASSWORD):
    """Post a reset request."""
    return client.post(
        reverse("recovery-complete"),
        {"token": token, "password": password},
        content_type="application/json",
    )


def decide(client, target, approve: bool = True, note: str = ""):
    """Record a super administrator decision."""
    return client.post(
        reverse("recovery-decision", args=[target.pk]),
        {"approve": approve, "note": note},
        content_type="application/json",
    )


def login(client, password: str = PASSWORD):
    """Post a password login."""
    return client.post(
        reverse("login"),
        {"username": EMAIL, "password": password},
        content_type="application/json",
    )


def token_from_email(message) -> str:
    """Extract the reset token from the link contained in the message body."""
    match = re.search(r"https?://\S+", message.body)
    assert match is not None
    return parse_qs(urlparse(match.group(0)).query)["token"][0]


def make_row(patient: User, **kwargs) -> AccountRecoveryRequest:
    """Insert a recovery request directly for state-focused tests."""
    return AccountRecoveryRequest.objects.create(
        user=patient,
        **{
            "reference": kwargs.pop("reference", "FICTITIO1234"),
            **kwargs,
        },
    )


def mature(row: AccountRecoveryRequest) -> None:
    """Backdate the request past the 48-hour safety delay."""
    AccountRecoveryRequest.objects.filter(pk=row.pk).update(
        requested_at=timezone.now() - timedelta(hours=49)
    )
    row.refresh_from_db()


def approve(admin_client, patient: User) -> AccountRecoveryRequest:
    """Run a request and its approval, returning the approved row."""
    assert request_recovery(admin_client).status_code == 202
    row = AccountRecoveryRequest.objects.get(user=patient)
    assert decide(admin_client, row).status_code == 200
    row.refresh_from_db()
    return row


def test_request_creates_a_pending_row_and_notifies(patient: User, client) -> None:
    """A request is recorded, audited and acknowledged by email."""
    response = request_recovery(client)

    assert response.status_code == 202
    row = AccountRecoveryRequest.objects.get(user=patient)
    assert row.status == AccountRecoveryRequest.Status.PENDING
    assert row.decided_at is None
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == [EMAIL]
    assert row.reference in mail.outbox[0].body
    assert AuditLog.objects.filter(action="auth.recovery_requested", actor_id=patient.pk).exists()


def test_unknown_address_is_indistinguishable(client) -> None:
    """An address without an account gets the same answer and no mail."""
    response = request_recovery(client, email="fictitious-unknown@example.test")

    assert response.status_code == 202
    assert not AccountRecoveryRequest.objects.exists()
    assert not mail.outbox


def test_duplicate_request_does_not_create_a_second_row(patient: User, client) -> None:
    """One active request per account, and no mail flood."""
    request_recovery(client)
    mail.outbox.clear()

    response = request_recovery(client)

    assert response.status_code == 202
    assert AccountRecoveryRequest.objects.filter(user=patient).count() == 1
    assert not mail.outbox


def test_request_is_throttled(client) -> None:
    """Repeated requests are rate limited."""
    statuses = [request_recovery(client).status_code for _ in range(4)]

    assert statuses[-1] == 429


def test_reset_before_the_delay_is_refused(admin_client, patient: User, client) -> None:
    """An approved link does not work during the 48-hour window."""
    approve(admin_client, patient)
    token = token_from_email(mail.outbox[-1])

    response = complete(client, token)

    assert response.status_code == 400
    patient.refresh_from_db()
    assert patient.check_password(PASSWORD)


def test_full_recovery_resets_everything(admin_client, patient: User, client) -> None:
    """Approval, delay, reset, session revocation and fresh codes."""
    row = approve(admin_client, patient)
    token = token_from_email(mail.outbox[-1])
    DeviceSession.objects.create(
        user=patient,
        session_key_hash=hash_session_key("fictitious-recovery-session"),
        expires_at=timezone.now() + timedelta(minutes=10),
    )
    RecoveryCode.objects.create(user=patient, code_hash="fictitious-old-code-hash")
    mature(row)

    response = complete(client, token)

    assert response.status_code == 200
    body = response.json()
    assert body["reset"] is True
    assert len(body["recoveryCodes"]) == 10

    patient.refresh_from_db()
    assert patient.check_password(NEW_PASSWORD)
    assert patient.check_password(PASSWORD) is False
    row.refresh_from_db()
    assert row.status == AccountRecoveryRequest.Status.COMPLETED
    assert row.completed_at is not None
    assert not DeviceSession.objects.filter(user=patient, revoked_at__isnull=True).exists()
    assert RecoveryCode.objects.filter(user=patient).count() == 10
    assert RecoveryCode.objects.filter(user=patient, used_at__isnull=True).count() == 10
    assert AuditLog.objects.filter(action="auth.recovery_completed", actor_id=patient.pk).exists()
    assert login(client, NEW_PASSWORD).status_code == 200


def test_rejected_request_sends_no_link(admin_client, patient: User) -> None:
    """A refusal is recorded and the account is left untouched."""
    request_recovery(admin_client)
    row = AccountRecoveryRequest.objects.get(user=patient)

    response = decide(admin_client, row, approve=False, note="identity unclear")

    assert response.status_code == 200
    assert response.json()["status"] == AccountRecoveryRequest.Status.REJECTED
    row.refresh_from_db()
    assert row.decided_by is not None
    assert row.decision_note == "identity unclear"
    assert "token=" not in mail.outbox[-1].body
    assert AuditLog.objects.filter(action="auth.recovery_rejected").exists()


def test_decision_is_allowed_once(admin_client, patient: User) -> None:
    """A decided request cannot be decided again."""
    request_recovery(admin_client)
    row = AccountRecoveryRequest.objects.get(user=patient)
    assert decide(admin_client, row).status_code == 200

    assert decide(admin_client, row, approve=False).status_code == 404


def test_token_cannot_be_replayed(admin_client, patient: User, client) -> None:
    """The same reset token works exactly once."""
    row = approve(admin_client, patient)
    token = token_from_email(mail.outbox[-1])
    mature(row)

    assert complete(client, token).status_code == 200
    assert complete(client, token, password="Other-Passphrase-77!").status_code == 400


def test_weak_password_is_refused(admin_client, patient: User, client) -> None:
    """The reset enforces the same password policy as registration."""
    row = approve(admin_client, patient)
    token = token_from_email(mail.outbox[-1])
    mature(row)

    response = complete(client, token, password="short")

    assert response.status_code == 400
    assert "password" in response.json()
    patient.refresh_from_db()
    assert patient.check_password(PASSWORD)
    row.refresh_from_db()
    assert row.status == AccountRecoveryRequest.Status.APPROVED


def test_token_is_bound_to_the_owner(admin_client, patient: User, client) -> None:
    """A token carrying another account id is refused."""
    row = approve(admin_client, patient)
    mature(row)
    other = User.objects.create_user(
        username="fictitious-recovery-other",
        password=PASSWORD,
        role=User.Role.PATIENT,
    )
    forged = signing.dumps(
        {"rid": row.pk, "uid": other.pk},
        salt=RECOVERY_TOKEN_SALT,
        compress=True,
    )

    assert complete(client, forged).status_code == 400
    patient.refresh_from_db()
    assert patient.check_password(PASSWORD)


def test_expired_token_is_refused(admin_client, patient: User, client, monkeypatch) -> None:
    """A link older than seven days cannot reset anything."""
    row = approve(admin_client, patient)
    token = token_from_email(mail.outbox[-1])
    mature(row)
    now = time.time()
    monkeypatch.setattr(
        signing.time,
        "time",
        lambda: now + 2 * RECOVERY_TOKEN_MAX_AGE,
    )

    assert complete(client, token).status_code == 400
    patient.refresh_from_db()
    assert patient.check_password(PASSWORD)


def test_list_is_reserved_to_the_super_admin(admin_client, patient: User) -> None:
    """Only the super administrator sees recovery requests."""
    request_recovery(admin_client)

    response = admin_client.get(reverse("recovery-requests"))

    assert response.status_code == 200
    rows = response.json()["requests"]
    assert len(rows) == 1
    assert rows[0]["user_id"] == patient.pk
    assert rows[0]["reference"]
    assert rows[0]["eligible_at"]


def test_patient_and_doctor_cannot_decide(patient: User, client) -> None:
    """Medical roles and patients never administer recoveries."""
    row = make_row(patient)
    doctor = User.objects.create_user(
        username="fictitious-recovery-doctor",
        password=PASSWORD,
        role=User.Role.DOCTOR,
    )

    client.force_login(patient)
    assert client.get(reverse("recovery-requests")).status_code == 403
    assert decide(client, row).status_code == 403

    client.force_login(doctor)
    assert client.get(reverse("recovery-requests")).status_code == 403
    assert decide(client, row).status_code == 403

    row.refresh_from_db()
    assert row.status == AccountRecoveryRequest.Status.PENDING


def test_anonymous_cannot_administer_recoveries(client) -> None:
    """Anonymous callers are refused on the administrative routes."""
    row = make_row(User.objects.create_user(username="fictitious-recovery-nobody"))

    assert client.get(reverse("recovery-requests")).status_code in {401, 403}
    assert decide(client, row).status_code in {401, 403}


def test_audit_holds_no_secret(admin_client, patient: User, client) -> None:
    """Tokens, passwords and addresses never reach the audit log."""
    row = approve(admin_client, patient)
    token = token_from_email(mail.outbox[-1])
    mature(row)
    complete(client, token)

    entries = list(
        AuditLog.objects.values("actor_role", "action", "target_type", "target_id", "metadata")
    )
    logged = str(entries)
    assert token not in logged
    assert PASSWORD not in logged
    assert NEW_PASSWORD not in logged
    assert EMAIL not in logged


def test_browser_recovery_requires_a_csrf_token() -> None:
    """The public recovery endpoints refuse cross-site posts."""
    strict = Client(enforce_csrf_checks=True)

    refused = strict.post(
        reverse("recovery-request"),
        {"email": EMAIL},
        content_type="application/json",
    )
    assert refused.status_code == 403

    token = strict.get(reverse("csrf")).json()["csrfToken"]
    accepted = strict.post(
        reverse("recovery-request"),
        {"email": EMAIL},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )
    assert accepted.status_code == 202


def test_reset_link_is_emitted_only_on_approval(admin_client, patient: User) -> None:
    """The token is created with the approval mail, not before."""
    request_recovery(admin_client)
    assert "token=" not in mail.outbox[-1].body

    row = AccountRecoveryRequest.objects.get(user=patient)
    assert make_recovery_token(row)
    decide(admin_client, row)
    assert "token=" in mail.outbox[-1].body
