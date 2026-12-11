"""Shared fixtures for patient tests."""

from __future__ import annotations

import base64

import pytest

from apps.patients import crypto

TEST_MASTER_KEY = base64.b64encode(b"m" * crypto.KEY_SIZE).decode("ascii")


@pytest.fixture(autouse=True)
def configured_master_key(settings) -> None:
    """Use a deterministic master key in every patient test."""
    settings.MASTER_KEY = TEST_MASTER_KEY
