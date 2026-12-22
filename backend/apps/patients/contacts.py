"""Structured emergency contacts stored inside encrypted medical entries.

A contact is one encrypted entry of type ``emergency_contact`` with a fixed
JSON shape: ``name``, ``phone`` (E.164), optional ``relationship`` and
``notify_sms``. Older free-form entries stay readable: validation applies to
new writes only, and a legacy payload is simply never used for SMS notices.
"""

from __future__ import annotations

from typing import Any

from apps.notifications.sms import SmsInvalidNumber, normalize_phone

#: Maximum lengths of the display values, matching the dedicated form.
MAX_NAME_LENGTH = 150
MAX_RELATIONSHIP_LENGTH = 80


class EmergencyContactError(ValueError):
    """The emergency contact payload is malformed."""


def normalize_emergency_contact(payload: Any) -> dict[str, Any]:
    """Validate and normalise one emergency contact payload.

    ``name`` and ``phone`` are required; ``relationship`` is optional and
    ``notify_sms`` defaults to ``False``. Unknown keys are dropped so the
    encrypted entry always has the documented shape.
    """
    if not isinstance(payload, dict):
        raise EmergencyContactError("An emergency contact must be a JSON object.")

    name = payload.get("name")
    if not isinstance(name, str) or not name.strip():
        raise EmergencyContactError("The contact name is required.")
    name = " ".join(name.split())
    if len(name) > MAX_NAME_LENGTH:
        raise EmergencyContactError("The contact name is too long.")

    raw_phone = payload.get("phone")
    if not isinstance(raw_phone, str) or not raw_phone.strip():
        raise EmergencyContactError("The contact phone is required.")
    try:
        phone = normalize_phone(raw_phone)
    except SmsInvalidNumber as exc:
        raise EmergencyContactError("The contact phone is invalid.") from exc

    relationship = payload.get("relationship", "")
    if relationship is None:
        relationship = ""
    if not isinstance(relationship, str):
        raise EmergencyContactError("The contact relationship is invalid.")
    relationship = " ".join(relationship.split())
    if len(relationship) > MAX_RELATIONSHIP_LENGTH:
        raise EmergencyContactError("The contact relationship is too long.")

    notify_sms = payload.get("notify_sms", False)
    if not isinstance(notify_sms, bool):
        raise EmergencyContactError("The SMS preference is invalid.")

    return {
        "name": name,
        "phone": phone,
        "relationship": relationship,
        "notify_sms": notify_sms,
    }


def emergency_contact_from_payload(payload: Any) -> dict[str, Any] | None:
    """Return a normalised contact, or ``None`` for a legacy/invalid payload."""
    try:
        return normalize_emergency_contact(payload)
    except EmergencyContactError:
        return None
