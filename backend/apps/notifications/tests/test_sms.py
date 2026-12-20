"""Tests for the optional SMS transport (PAT-09)."""

from __future__ import annotations

import base64
import json
from urllib.parse import parse_qs

import pytest
from apps.notifications import sms


@pytest.fixture(autouse=True)
def sms_settings(settings) -> None:
    """Start every test with SMS disabled and neutral settings."""
    settings.SMS_PROVIDER = ""
    settings.SMS_API_URL = ""
    settings.SMS_ACCOUNT_SID = ""
    settings.SMS_API_KEY = ""
    settings.SMS_API_SECRET = ""
    settings.SMS_SENDER = ""
    settings.SMS_TIMEOUT = 10.0


class FakeResponse:
    """Minimal HTTP response double."""

    def __init__(self, status: int, payload: bytes = b"{}") -> None:
        self.status = status
        self.payload = payload

    def read(self, size: int) -> bytes:
        return self.payload[:size]


class FakeConnection:
    """Minimal HTTPS connection double recording the outgoing request."""

    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.request_args: tuple | None = None
        self.response_status = 200
        self.response_payload = b"{}"
        self.error: Exception | None = None
        self.closed = False
        FakeConnection.last = self

    def request(self, method: str, path: str, body=None, headers=None) -> None:
        self.request_args = (method, path, body, headers)

    def getresponse(self) -> FakeResponse:
        if self.error is not None:
            raise self.error
        return FakeResponse(self.response_status, self.response_payload)

    def close(self) -> None:
        self.closed = True


def test_normalize_phone_accepts_moroccan_formats() -> None:
    """Local and international Moroccan numbers converge to E.164."""
    assert sms.normalize_phone("06 12 34 56 78") == "+212612345678"
    assert sms.normalize_phone("+212 6-12-34-56-78") == "+212612345678"
    assert sms.normalize_phone("00212612345678") == "+212612345678"
    assert sms.normalize_phone("+33 6 12 34 56 78") == "+33612345678"


@pytest.mark.parametrize(
    "raw",
    ["", "not-a-number", "06123456", "+2126123456789012", "0612345678x"],
)
def test_normalize_phone_rejects_invalid_numbers(raw: str) -> None:
    """Malformed destinations are refused before any provider call."""
    with pytest.raises(sms.SmsInvalidNumber):
        sms.normalize_phone(raw)


def test_disabled_provider_raises_not_configured(monkeypatch) -> None:
    """Empty SMS_PROVIDER never pretends to send."""
    monkeypatch.setattr(
        sms,
        "_post",
        lambda *args, **kwargs: pytest.fail("No request when disabled."),
    )

    with pytest.raises(sms.SmsNotConfigured):
        sms.send_sms("+212612345678", "Fictitious notice")


def test_unknown_provider_is_refused(settings) -> None:
    """An unsupported provider name fails closed."""
    settings.SMS_PROVIDER = "unknown"

    with pytest.raises(sms.SmsNotConfigured):
        sms.send_sms("+212612345678", "Fictitious notice")


def test_twilio_request_is_signed_and_encoded(settings, monkeypatch) -> None:
    """Twilio receives basic auth and the documented form fields."""
    settings.SMS_PROVIDER = "twilio"
    settings.SMS_ACCOUNT_SID = "ACfictitious"
    settings.SMS_API_KEY = "fictitious-token"
    settings.SMS_SENDER = "+212600000000"
    calls: list[tuple] = []

    def fake_post(url, data, headers, timeout):
        calls.append((url, data, headers, timeout))
        return b"{}"

    monkeypatch.setattr(sms, "_post", fake_post)

    sms.send_sms("06 12 34 56 78", "Fictitious emergency notice")

    assert len(calls) == 1
    url, data, headers, timeout = calls[0]
    assert url == ("https://api.twilio.com/2010-04-01/Accounts/ACfictitious/Messages.json")
    assert headers["Authorization"] == "Basic " + base64.b64encode(
        b"ACfictitious:fictitious-token"
    ).decode("ascii")
    assert headers["Content-Type"] == "application/x-www-form-urlencoded"
    fields = parse_qs(data.decode("utf-8"))
    assert fields == {
        "To": ["+212612345678"],
        "From": ["+212600000000"],
        "Body": ["Fictitious emergency notice"],
    }
    assert timeout == 10.0


def test_twilio_requires_complete_settings(settings) -> None:
    """A partially configured provider is refused, not called."""
    settings.SMS_PROVIDER = "twilio"
    settings.SMS_ACCOUNT_SID = "ACfictitious"

    with pytest.raises(sms.SmsNotConfigured):
        sms.send_sms("+212612345678", "Fictitious notice")


def test_vonage_success_parses_status_zero(settings, monkeypatch) -> None:
    """Vonage accepts a message when messages[0].status is 0."""
    settings.SMS_PROVIDER = "vonage"
    settings.SMS_API_KEY = "fictitious-key"
    settings.SMS_API_SECRET = "fictitious-secret"
    settings.SMS_SENDER = "APEscours"
    captured: dict[str, bytes] = {}

    def fake_post(url, data, headers, timeout):
        captured["url"] = url  # type: ignore[assignment]
        captured["data"] = data
        return json.dumps({"messages": [{"status": "0"}]}).encode("utf-8")

    monkeypatch.setattr(sms, "_post", fake_post)

    sms.send_sms("+212612345678", "Fictitious notice")

    assert captured["url"] == sms.VONAGE_URL
    fields = parse_qs(captured["data"].decode("utf-8"))
    assert fields["to"] == ["212612345678"]
    assert fields["from"] == ["APEscours"]
    assert fields["text"] == ["Fictitious notice"]


def test_vonage_non_zero_status_is_a_delivery_failure(settings, monkeypatch) -> None:
    """A provider refusal is surfaced as a generic delivery error."""
    settings.SMS_PROVIDER = "vonage"
    settings.SMS_API_KEY = "fictitious-key"
    settings.SMS_API_SECRET = "fictitious-secret"
    settings.SMS_SENDER = "APEscours"
    monkeypatch.setattr(
        sms,
        "_post",
        lambda *args, **kwargs: json.dumps({"messages": [{"status": "4"}]}).encode(),
    )

    with pytest.raises(sms.SmsDeliveryError):
        sms.send_sms("+212612345678", "Fictitious notice")


def test_generic_aggregator_posts_json_with_bearer(settings, monkeypatch) -> None:
    """The generic adapter matches the documented Moroccan aggregator contract."""
    settings.SMS_PROVIDER = "generic"
    settings.SMS_API_URL = "https://sms.example.test/v1/messages"
    settings.SMS_API_KEY = "fictitious-bearer"
    settings.SMS_SENDER = "APEscours"
    captured: dict[str, object] = {}

    def fake_post(url, data, headers, timeout):
        captured.update(url=url, data=data, headers=headers, timeout=timeout)
        return b"{}"

    monkeypatch.setattr(sms, "_post", fake_post)

    sms.send_sms("0612345678", "Fictitious notice")

    assert captured["url"] == "https://sms.example.test/v1/messages"
    assert captured["headers"] == {
        "Authorization": "Bearer fictitious-bearer",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    assert json.loads(captured["data"]) == {
        "to": "+212612345678",
        "sender": "APEscours",
        "text": "Fictitious notice",
    }


def test_generic_requires_https(monkeypatch) -> None:
    """A plain HTTP aggregator URL is refused by the transport."""
    monkeypatch.setattr(
        sms.http.client,
        "HTTPSConnection",
        lambda *args, **kwargs: pytest.fail("No connection for plain HTTP."),
    )

    with pytest.raises(sms.SmsDeliveryError):
        sms._post("http://sms.example.test/v1/messages", b"{}", {}, 5.0)


def test_post_sends_request_and_reads_response(monkeypatch) -> None:
    """The HTTPS helper performs one bounded POST and closes the connection."""
    monkeypatch.setattr(sms.http.client, "HTTPSConnection", FakeConnection)

    payload = sms._post(
        "https://sms.example.test:8443/v1/messages?zone=ma",
        b'{"x": 1}',
        {"Content-Type": "application/json"},
        7.5,
    )

    connection = FakeConnection.last
    assert payload == b"{}"
    assert connection.host == "sms.example.test"
    assert connection.port == 8443
    assert connection.timeout == 7.5
    assert connection.request_args == (
        "POST",
        "/v1/messages?zone=ma",
        b'{"x": 1}',
        {"Content-Type": "application/json"},
    )
    assert connection.closed is True


def test_post_rejects_non_success_status(monkeypatch) -> None:
    """A non-2xx provider answer raises a delivery error."""
    monkeypatch.setattr(sms.http.client, "HTTPSConnection", FakeConnection)
    original_init = FakeConnection.__init__

    def init(instance, host, port, timeout):
        original_init(instance, host, port, timeout)
        instance.response_status = 500

    monkeypatch.setattr(FakeConnection, "__init__", init)

    with pytest.raises(sms.SmsDeliveryError):
        sms._post("https://sms.example.test/v1/messages", b"{}", {}, 5.0)


def test_post_wraps_network_errors(monkeypatch) -> None:
    """An unreachable provider becomes a generic delivery error."""
    monkeypatch.setattr(sms.http.client, "HTTPSConnection", FakeConnection)
    original_init = FakeConnection.__init__

    def init(instance, host, port, timeout):
        original_init(instance, host, port, timeout)
        instance.error = OSError("fictitious outage")

    monkeypatch.setattr(FakeConnection, "__init__", init)

    with pytest.raises(sms.SmsDeliveryError):
        sms._post("https://sms.example.test/v1/messages", b"{}", {}, 5.0)


def test_invalid_body_is_refused(settings) -> None:
    """Empty and oversized bodies are rejected before any provider call."""
    settings.SMS_PROVIDER = "generic"
    settings.SMS_API_URL = "https://sms.example.test/v1/messages"
    settings.SMS_API_KEY = "fictitious-bearer"
    settings.SMS_SENDER = "APEscours"

    with pytest.raises(sms.SmsError):
        sms.send_sms("+212612345678", "   ")
    with pytest.raises(sms.SmsError):
        sms.send_sms("+212612345678", "x" * (sms.MAX_BODY_LENGTH + 1))


def test_logs_never_contain_phone_or_body(settings, monkeypatch, caplog) -> None:
    """Delivery logging stays neutral even when the provider fails."""
    settings.SMS_PROVIDER = "generic"
    settings.SMS_API_URL = "https://sms.example.test/v1/messages"
    settings.SMS_API_KEY = "fictitious-bearer"
    settings.SMS_SENDER = "APEscours"
    caplog.set_level("INFO", logger="apps.notifications.sms")

    def fake_post(*args, **kwargs):
        return b"{}"

    monkeypatch.setattr(sms, "_post", fake_post)
    sms.send_sms("+212612345678", "Fictitious secret body")

    assert "sms.delivered" in caplog.text
    assert "+212612345678" not in caplog.text
    assert "Fictitious secret body" not in caplog.text
    assert "fictitious-bearer" not in caplog.text
