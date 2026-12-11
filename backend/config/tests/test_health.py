"""Tests for the operational endpoints."""

from __future__ import annotations

from django.urls import reverse


def test_health_endpoint_returns_ok(client) -> None:
    """The health endpoint answers 200 without authentication."""
    response = client.get(reverse("health"))

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
