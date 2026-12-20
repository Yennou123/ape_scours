"""Tests for the optional ClamAV document scanner."""

from __future__ import annotations

import struct

import pytest

from apps.documents import antivirus


class FakeConnection:
    """Minimal socket double recording the INSTREAM conversation."""

    def __init__(self, response: bytes) -> None:
        self.response = response
        self.sent = b""
        self.timeout: float | None = None

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, *args) -> bool:
        return False

    def settimeout(self, value: float) -> None:
        self.timeout = value

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def recv(self, size: int) -> bytes:
        chunk, self.response = self.response[:size], self.response[size:]
        return chunk


def test_scan_is_skipped_without_configured_daemon(settings, monkeypatch) -> None:
    """Development without ClamAV keeps uploads available."""
    settings.CLAMAV_HOST = ""

    def refuse_connection(*args, **kwargs):
        pytest.fail("No connection should be opened without CLAMAV_HOST.")

    monkeypatch.setattr(antivirus.socket, "create_connection", refuse_connection)

    antivirus.scan(b"%PDF-1.7 fictitious")


def test_scan_sends_the_clamav_instream_protocol(settings, monkeypatch) -> None:
    """The payload is framed as documented by ClamAV and a clean scan passes."""
    settings.CLAMAV_HOST = "clamav.test"
    settings.CLAMAV_PORT = 3310
    settings.CLAMAV_TIMEOUT = 5
    connection = FakeConnection(b"stream: OK\0")

    def connect(address, timeout):
        assert address == ("clamav.test", 3310)
        assert timeout == 5
        return connection

    monkeypatch.setattr(antivirus.socket, "create_connection", connect)
    payload = b"%PDF-1.7 fictitious"

    antivirus.scan(payload)

    expected = b"zINSTREAM\0" + struct.pack("!I", len(payload)) + payload + struct.pack("!I", 0)
    assert connection.sent == expected
    assert connection.timeout == 5


def test_scan_rejects_an_infected_document(settings, monkeypatch) -> None:
    """A FOUND verdict is surfaced as a distinct rejection."""
    settings.CLAMAV_HOST = "clamav.test"
    connection = FakeConnection(b"stream: Eicar-Test-Signature FOUND\0")
    monkeypatch.setattr(
        antivirus.socket,
        "create_connection",
        lambda address, timeout: connection,
    )

    with pytest.raises(antivirus.VirusDetected):
        antivirus.scan(b"%PDF-1.7 fictitious")


def test_scan_fails_closed_when_daemon_is_unreachable(settings, monkeypatch) -> None:
    """A configured but unavailable scanner must not silently skip scanning."""
    settings.CLAMAV_HOST = "clamav.test"

    def refuse_connection(address, timeout):
        raise OSError("fictitious connection failure")

    monkeypatch.setattr(antivirus.socket, "create_connection", refuse_connection)

    with pytest.raises(antivirus.AntivirusUnavailable):
        antivirus.scan(b"%PDF-1.7 fictitious")


def test_scan_treats_an_unexpected_verdict_as_unavailable(settings, monkeypatch) -> None:
    """Only explicit OK and FOUND verdicts are trusted."""
    settings.CLAMAV_HOST = "clamav.test"
    connection = FakeConnection(b"stream: ERROR\0")
    monkeypatch.setattr(
        antivirus.socket,
        "create_connection",
        lambda address, timeout: connection,
    )

    with pytest.raises(antivirus.AntivirusUnavailable):
        antivirus.scan(b"%PDF-1.7 fictitious")
