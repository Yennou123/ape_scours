"""Optional ClamAV scanning for uploaded documents.

The client speaks the ClamAV daemon INSTREAM protocol over TCP and uses only
the standard library. Scanning is enabled when ``CLAMAV_HOST`` is set. A
configured but unreachable daemon fails closed: uploads are refused rather
than stored unscanned.
"""

from __future__ import annotations

import logging
import socket
import struct

from django.conf import settings

logger = logging.getLogger(__name__)

#: Size of each INSTREAM chunk sent to the daemon.
CHUNK_SIZE = 64 * 1024

#: Upper bound on the daemon response, to avoid reading unbounded data.
MAX_RESPONSE = 4096


class AntivirusError(Exception):
    """Base class for document scanning failures."""


class AntivirusUnavailable(AntivirusError):
    """The scanner is configured but cannot answer."""


class VirusDetected(AntivirusError):
    """The scanner found a known malicious signature."""


def scan(data: bytes) -> None:
    """Scan document bytes with ClamAV, or skip when no daemon is configured.

    Raises ``VirusDetected`` for an infected document and
    ``AntivirusUnavailable`` when a configured daemon cannot be reached or
    returns an unexpected verdict.
    """
    host = (getattr(settings, "CLAMAV_HOST", "") or "").strip()
    if not host:
        return

    port = int(getattr(settings, "CLAMAV_PORT", 3310))
    timeout = float(getattr(settings, "CLAMAV_TIMEOUT", 10))

    try:
        with socket.create_connection((host, port), timeout=timeout) as connection:
            connection.settimeout(timeout)
            connection.sendall(b"zINSTREAM\0")
            for start in range(0, len(data), CHUNK_SIZE):
                chunk = data[start : start + CHUNK_SIZE]
                connection.sendall(struct.pack("!I", len(chunk)))
                connection.sendall(chunk)
            connection.sendall(struct.pack("!I", 0))

            response = b""
            while b"\0" not in response and len(response) < MAX_RESPONSE:
                part = connection.recv(MAX_RESPONSE)
                if not part:
                    break
                response += part
    except OSError as exc:
        logger.warning("Antivirus scan unavailable (%s).", exc.__class__.__name__)
        raise AntivirusUnavailable("Antivirus scan unavailable.") from exc

    verdict = response.split(b"\0", 1)[0].decode("ascii", "replace").strip()
    if verdict.endswith("OK"):
        return
    if verdict.endswith("FOUND"):
        logger.warning("Antivirus rejected an uploaded document.")
        raise VirusDetected("The document was rejected.")
    logger.warning("Unexpected antivirus response.")
    raise AntivirusUnavailable("Antivirus scan unavailable.")
