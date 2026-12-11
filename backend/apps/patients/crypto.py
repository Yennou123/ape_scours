"""Envelope encryption for medical data (AES-256-GCM).

Two layers:

* a master key, kept outside the database (``MASTER_KEY`` environment
  variable, base64-encoded, 32 bytes);
* one random data key per patient, stored encrypted by the master key.

Every ciphertext is bound to its context with associated data (AAD): a value
copied from another patient, another entry or another field fails to decrypt.
Ciphertexts are prefixed with their version (``v1:``) so a future key
rotation can read old values.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

KEY_SIZE = 32
NONCE_SIZE = 12
VERSION = "v1"
PREFIX = f"{VERSION}:"


class EncryptionError(Exception):
    """Raised when a ciphertext is malformed, unauthentic or undecryptable."""


def _decode_key(value: str, name: str) -> bytes:
    """Decode a base64 key and check its length."""
    try:
        key = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ImproperlyConfigured(f"{name} must be a base64-encoded {KEY_SIZE}-byte key.") from exc

    if len(key) != KEY_SIZE:
        raise ImproperlyConfigured(f"{name} must be a base64-encoded {KEY_SIZE}-byte key.")
    return key


def master_key() -> bytes:
    """Return the master key from settings, decoded."""
    raw = getattr(settings, "MASTER_KEY", None)
    if not raw:
        raise ImproperlyConfigured("MASTER_KEY is not configured.")
    return _decode_key(raw, "MASTER_KEY")


def generate_data_key() -> bytes:
    """Return a fresh random data key."""
    return AESGCM.generate_key(bit_length=KEY_SIZE * 8)


def build_aad(*parts: object) -> bytes:
    """Build associated data binding a ciphertext to its context."""
    return ":".join(str(part) for part in parts).encode("utf-8")


def seal(key: bytes, plaintext: bytes, *, aad: bytes) -> str:
    """Encrypt ``plaintext`` and return a versioned, base64 ciphertext."""
    if len(key) != KEY_SIZE:
        raise ValueError(f"The encryption key must be {KEY_SIZE} bytes long.")
    nonce = os.urandom(NONCE_SIZE)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, aad)
    return PREFIX + base64.b64encode(nonce + ciphertext).decode("ascii")


def unseal(key: bytes, sealed: str, *, aad: bytes) -> bytes:
    """Authenticate and decrypt a ciphertext produced by :func:`seal`."""
    if not isinstance(sealed, str) or not sealed.startswith(PREFIX):
        raise EncryptionError("Unsupported ciphertext format.")

    payload = sealed[len(PREFIX) :]
    try:
        blob = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise EncryptionError("Unsupported ciphertext format.") from exc

    if len(blob) <= NONCE_SIZE:
        raise EncryptionError("Unsupported ciphertext format.")

    nonce, ciphertext = blob[:NONCE_SIZE], blob[NONCE_SIZE:]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise EncryptionError("Ciphertext cannot be authenticated.") from exc


def encrypt_json(key: bytes, data: dict[str, Any], *, aad: bytes) -> str:
    """Encrypt a JSON-serialisable dictionary."""
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return seal(key, canonical.encode("utf-8"), aad=aad)


def decrypt_json(key: bytes, sealed: str, *, aad: bytes) -> dict[str, Any]:
    """Decrypt a dictionary produced by :func:`encrypt_json`."""
    plaintext = unseal(key, sealed, aad=aad)
    try:
        data = json.loads(plaintext)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EncryptionError("Decrypted payload is not valid JSON.") from exc

    if not isinstance(data, dict):
        raise EncryptionError("Decrypted payload is not a JSON object.")
    return data


def wrap_data_key(data_key: bytes) -> str:
    """Encrypt a patient data key with the master key."""
    return seal(master_key(), data_key, aad=build_aad("data-key", VERSION))


def unwrap_data_key(wrapped: str) -> bytes:
    """Decrypt a patient data key with the master key."""
    data_key = unseal(master_key(), wrapped, aad=build_aad("data-key", VERSION))
    if len(data_key) != KEY_SIZE:
        raise EncryptionError("Wrapped data key has an unexpected length.")
    return data_key
