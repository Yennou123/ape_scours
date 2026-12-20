"""Optional SMS transport for patient notices (PAT-09).

Only the standard library is used. A provider is selected with
``SMS_PROVIDER``: ``twilio``, ``vonage`` or ``generic`` for a Moroccan
aggregator exposing a JSON HTTP API. When ``SMS_PROVIDER`` is empty, SMS is
disabled and :func:`send_sms` raises ``SmsNotConfigured`` instead of silently
pretending to deliver. Phone numbers and message bodies never reach the logs.
"""

from __future__ import annotations

import base64
import http.client
import json
import logging
import re
from urllib.parse import quote, urlencode, urlparse

from django.conf import settings

logger = logging.getLogger(__name__)

#: Maximum accepted SMS length (concatenated SMS is billed per segment).
MAX_BODY_LENGTH = 480

#: Upper bound on a provider response, to avoid reading unbounded data.
MAX_RESPONSE = 8192

#: Local Moroccan mobile numbers (05/06/07) converted to E.164.
_MOROCCAN_LOCAL = re.compile(r"^0([5-7]\d{8})$")
_E164 = re.compile(r"^\+[1-9]\d{7,14}$")
_SEPARATORS = re.compile(r"[\s.\-()]+")

TWILIO_URL = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
VONAGE_URL = "https://rest.nexmo.com/sms/json"


class SmsError(Exception):
    """Base class for SMS failures."""


class SmsNotConfigured(SmsError):
    """No SMS provider is configured (or a required setting is missing)."""


class SmsInvalidNumber(SmsError):
    """The destination is not a usable E.164 phone number."""


class SmsDeliveryError(SmsError):
    """The provider could not be reached or refused the message."""


def normalize_phone(raw: str) -> str:
    """Return an E.164 number, accepting common Moroccan local formats.

    ``06 12 34 56 78``, ``+212612345678`` and ``00212612345678`` are all
    normalised to ``+212612345678``. Invalid input raises ``SmsInvalidNumber``.
    """
    compact = _SEPARATORS.sub("", (raw or "").strip())
    if compact.startswith("00"):
        compact = "+" + compact[2:]
    match = _MOROCCAN_LOCAL.fullmatch(compact)
    if match:
        compact = "+212" + match.group(1)
    if not _E164.fullmatch(compact):
        raise SmsInvalidNumber("Invalid phone number.")
    return compact


def is_configured() -> bool:
    """Return whether an SMS provider is selected in the environment."""
    return bool((getattr(settings, "SMS_PROVIDER", "") or "").strip())


def _post(url: str, data: bytes, headers: dict[str, str], timeout: float) -> bytes:
    """POST to an HTTPS provider endpoint and return the bounded response."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise SmsDeliveryError("SMS provider URL must use HTTPS.")
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    connection = http.client.HTTPSConnection(
        parsed.hostname,
        parsed.port or 443,
        timeout=timeout,
    )
    try:
        connection.request("POST", path, body=data, headers=headers)
        response = connection.getresponse()
        payload = response.read(MAX_RESPONSE)
        status = response.status
    except (http.client.HTTPException, OSError, TimeoutError) as exc:
        raise SmsDeliveryError("SMS provider unavailable.") from exc
    finally:
        connection.close()

    if not 200 <= status < 300:
        raise SmsDeliveryError("SMS provider rejected the request.")
    return payload


def _send_twilio(phone: str, body: str) -> None:
    """Send through the Twilio Messages REST API."""
    sid = (getattr(settings, "SMS_ACCOUNT_SID", "") or "").strip()
    token = (getattr(settings, "SMS_API_KEY", "") or "").strip()
    sender = (getattr(settings, "SMS_SENDER", "") or "").strip()
    if not sid or not token or not sender:
        raise SmsNotConfigured("Twilio SMS settings are incomplete.")

    credentials = base64.b64encode(f"{sid}:{token}".encode("ascii")).decode("ascii")
    payload = urlencode({"To": phone, "From": sender, "Body": body}).encode("utf-8")
    headers = {
        "Authorization": f"Basic {credentials}",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    url = TWILIO_URL.format(sid=quote(sid, safe=""))
    _post(url, payload, headers, float(settings.SMS_TIMEOUT))


def _send_vonage(phone: str, body: str) -> None:
    """Send through the Vonage (Nexmo) SMS REST API."""
    key = (getattr(settings, "SMS_API_KEY", "") or "").strip()
    secret = (getattr(settings, "SMS_API_SECRET", "") or "").strip()
    sender = (getattr(settings, "SMS_SENDER", "") or "").strip()
    if not key or not secret or not sender:
        raise SmsNotConfigured("Vonage SMS settings are incomplete.")

    payload = urlencode(
        {
            "api_key": key,
            "api_secret": secret,
            "to": phone.lstrip("+"),
            "from": sender,
            "text": body,
        }
    ).encode("utf-8")
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    raw = _post(VONAGE_URL, payload, headers, float(settings.SMS_TIMEOUT))
    try:
        parsed = json.loads(raw.decode("utf-8"))
        status = str(parsed["messages"][0]["status"])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise SmsDeliveryError("Unexpected SMS provider response.") from exc
    if status != "0":
        raise SmsDeliveryError("SMS provider rejected the request.")


def _send_generic(phone: str, body: str) -> None:
    """Send through a JSON HTTP aggregator endpoint with a bearer token."""
    url = (getattr(settings, "SMS_API_URL", "") or "").strip()
    key = (getattr(settings, "SMS_API_KEY", "") or "").strip()
    sender = (getattr(settings, "SMS_SENDER", "") or "").strip()
    if not url or not key or not sender:
        raise SmsNotConfigured("Generic SMS settings are incomplete.")

    payload = json.dumps({"to": phone, "sender": sender, "text": body}).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    _post(url, payload, headers, float(settings.SMS_TIMEOUT))


_PROVIDERS = {
    "twilio": _send_twilio,
    "vonage": _send_vonage,
    "generic": _send_generic,
}


def send_sms(to: str, body: str) -> None:
    """Send one transactional SMS or raise a typed ``SmsError``.

    The destination is normalised to E.164 before any provider call. Logs
    never contain the destination, the body or any credential.
    """
    provider = (getattr(settings, "SMS_PROVIDER", "") or "").strip().lower()
    if not provider:
        raise SmsNotConfigured("No SMS provider is configured.")
    sender = _PROVIDERS.get(provider)
    if sender is None:
        raise SmsNotConfigured("Unknown SMS provider.")

    phone = normalize_phone(to)
    text = (body or "").strip()
    if not text or len(text) > MAX_BODY_LENGTH:
        raise SmsError("Invalid SMS body.")

    try:
        sender(phone, text)
    except SmsError:
        raise
    except Exception as exc:  # noqa: BLE001 - never leak provider internals
        logger.warning("sms.delivery_failed (%s)", exc.__class__.__name__)
        raise SmsDeliveryError("SMS provider unavailable.") from exc

    logger.info("sms.delivered")
