"""Tests for the envelope encryption primitives."""

from __future__ import annotations

import base64

import pytest
from django.core.exceptions import ImproperlyConfigured

from apps.patients import crypto
from apps.patients.crypto import EncryptionError

TEST_MASTER_KEY = base64.b64encode(b"m" * crypto.KEY_SIZE).decode("ascii")
AAD = crypto.build_aad("patient", 1, "medical_entry", "payload")


@pytest.fixture(autouse=True)
def configured_master_key(settings) -> None:
    """Provide a deterministic master key for every test."""
    settings.MASTER_KEY = TEST_MASTER_KEY


@pytest.fixture
def data_key() -> bytes:
    """Return a fresh patient data key."""
    return crypto.generate_data_key()


def test_seal_and_unseal_roundtrip(data_key: bytes) -> None:
    """A ciphertext decrypts back to the original plaintext."""
    sealed = crypto.seal(data_key, b"allergy: fictitious peanuts", aad=AAD)

    assert sealed.startswith(crypto.PREFIX)
    assert "allergy" not in sealed
    assert crypto.unseal(data_key, sealed, aad=AAD) == b"allergy: fictitious peanuts"


def test_same_plaintext_gives_different_ciphertexts(data_key: bytes) -> None:
    """The random nonce prevents ciphertext reuse."""
    first = crypto.seal(data_key, b"same payload", aad=AAD)
    second = crypto.seal(data_key, b"same payload", aad=AAD)

    assert first != second


def test_tampered_ciphertext_is_refused(data_key: bytes) -> None:
    """Any modification of the ciphertext breaks authentication."""
    sealed = crypto.seal(data_key, b"payload", aad=AAD)
    blob = bytearray(base64.b64decode(sealed[len(crypto.PREFIX) :]))
    blob[-1] ^= 0xFF
    tampered = crypto.PREFIX + base64.b64encode(bytes(blob)).decode("ascii")

    with pytest.raises(EncryptionError):
        crypto.unseal(data_key, tampered, aad=AAD)


def test_wrong_context_is_refused(data_key: bytes) -> None:
    """A ciphertext moved to another patient does not decrypt."""
    sealed = crypto.seal(data_key, b"payload", aad=AAD)
    other_context = crypto.build_aad("patient", 2, "medical_entry", "payload")

    with pytest.raises(EncryptionError):
        crypto.unseal(data_key, sealed, aad=other_context)


def test_wrong_key_is_refused(data_key: bytes) -> None:
    """A ciphertext encrypted with another data key does not decrypt."""
    sealed = crypto.seal(data_key, b"payload", aad=AAD)

    with pytest.raises(EncryptionError):
        crypto.unseal(crypto.generate_data_key(), sealed, aad=AAD)


@pytest.mark.parametrize("sealed", ["", "plaintext", "v2:abcd", "v1:", "v1:not-base64!!"])
def test_malformed_ciphertext_is_refused(data_key: bytes, sealed: str) -> None:
    """Anything that is not a versioned ciphertext is refused."""
    with pytest.raises(EncryptionError):
        crypto.unseal(data_key, sealed, aad=AAD)


def test_json_roundtrip(data_key: bytes) -> None:
    """A dictionary is encrypted and decrypted unchanged."""
    payload = {"substance": "fictitious-peanut", "severity": "high", "tags": ["a", "b"]}
    sealed = crypto.encrypt_json(data_key, payload, aad=AAD)

    assert crypto.decrypt_json(data_key, sealed, aad=AAD) == payload


def test_json_payload_must_be_an_object(data_key: bytes) -> None:
    """A decrypted value that is not an object is refused."""
    sealed = crypto.seal(data_key, b"[1, 2]", aad=AAD)

    with pytest.raises(EncryptionError):
        crypto.decrypt_json(data_key, sealed, aad=AAD)


def test_data_key_wrapping_roundtrip(data_key: bytes) -> None:
    """The patient data key survives the envelope wrap."""
    wrapped = crypto.wrap_data_key(data_key)

    assert wrapped.startswith(crypto.PREFIX)
    assert crypto.unwrap_data_key(wrapped) == data_key


def test_unwrap_with_another_master_key_is_refused(data_key: bytes, settings) -> None:
    """A data key cannot be unwrapped without the master key."""
    wrapped = crypto.wrap_data_key(data_key)
    settings.MASTER_KEY = base64.b64encode(b"n" * crypto.KEY_SIZE).decode("ascii")

    with pytest.raises(EncryptionError):
        crypto.unwrap_data_key(wrapped)


def test_master_key_is_required(settings) -> None:
    """Encryption refuses to run without a master key."""
    settings.MASTER_KEY = ""

    with pytest.raises(ImproperlyConfigured):
        crypto.master_key()


@pytest.mark.parametrize(
    "value",
    ["not-base64", base64.b64encode(b"too-short").decode("ascii")],
)
def test_invalid_master_key_is_refused(settings, value: str) -> None:
    """A master key that is not a 32-byte base64 value is refused."""
    settings.MASTER_KEY = value

    with pytest.raises(ImproperlyConfigured):
        crypto.master_key()
