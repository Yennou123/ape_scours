"""Tests for production security headers and content security policy."""

from __future__ import annotations

from django.urls import reverse

from config.middleware import ADMIN_CSP, API_CSP, PERMISSIONS_POLICY


def test_health_response_carries_security_headers(client) -> None:
    """Every API response gets CSP, referrer, permissions and nosniff headers."""
    response = client.get(reverse("health"))

    assert response.status_code == 200
    assert response["Content-Security-Policy"] == API_CSP
    assert response["Referrer-Policy"] == "no-referrer"
    assert response["Permissions-Policy"] == PERMISSIONS_POLICY
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["X-Frame-Options"] == "DENY"


def test_error_response_carries_security_headers(client) -> None:
    """Refusals and errors are protected too, not only successful reads."""
    response = client.get(reverse("me"))

    assert response.status_code in {401, 403}
    assert response["Content-Security-Policy"] == API_CSP
    assert response["Referrer-Policy"] == "no-referrer"


def test_admin_keeps_a_self_hosted_policy(client) -> None:
    """The Django admin gets its own policy and still cannot be framed."""
    response = client.get("/admin/login/")

    assert response.status_code == 200
    assert response["Content-Security-Policy"] == ADMIN_CSP
    assert "frame-ancestors 'none'" in response["Content-Security-Policy"]
    assert response["Referrer-Policy"] == "no-referrer"


def test_pwa_caddyfile_allows_camera_for_qr_scanning() -> None:
    """The PWA may use its own camera for QR scans; other sensors stay blocked."""
    from pathlib import Path

    caddyfile = (Path(__file__).resolve().parents[3] / "frontend" / "Caddyfile").read_text(
        encoding="utf-8"
    )

    assert (
        'Permissions-Policy "camera=(self), microphone=(), geolocation=(), payment=()"' in caddyfile
    )
    assert 'Permissions-Policy "camera=()' not in caddyfile


def test_production_settings_enforce_transport_and_clickjacking() -> None:
    """Production sets HSTS, secure cookies, no-referrer and frame denial."""
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    backend = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env.update(
        {
            "SECRET_KEY": "fictitious-production-secret-key-for-tests",
            "MASTER_KEY": "bW1tbW1tbW1tbW1tbW1tbW1tbW1tbW1tbW1tbW1tbW0=",
            "ALLOWED_HOSTS": "example.test",
            "DATABASE_URL": "postgresql://user:pass@localhost:5432/ape_scours",
            "EMAIL_HOST": "smtp.example.test",
            "DEFAULT_FROM_EMAIL": "no-reply@example.test",
        }
    )
    code = (
        "import json; from config.settings import prod; "
        "print(json.dumps({"
        "'ssl': prod.SECURE_SSL_REDIRECT, "
        "'session': prod.SESSION_COOKIE_SECURE, "
        "'csrf': prod.CSRF_COOKIE_SECURE, "
        "'hsts': prod.SECURE_HSTS_SECONDS, "
        "'subdomains': prod.SECURE_HSTS_INCLUDE_SUBDOMAINS, "
        "'preload': prod.SECURE_HSTS_PRELOAD, "
        "'nosniff': prod.SECURE_CONTENT_TYPE_NOSNIFF, "
        "'referrer': prod.SECURE_REFERRER_POLICY, "
        "'frame': prod.X_FRAME_OPTIONS, "
        "'proxy': list(prod.SECURE_PROXY_SSL_HEADER)}))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=backend,
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    values = json.loads(result.stdout)

    assert values == {
        "ssl": True,
        "session": True,
        "csrf": True,
        "hsts": 31_536_000,
        "subdomains": True,
        "preload": True,
        "nosniff": True,
        "referrer": "no-referrer",
        "frame": "DENY",
        "proxy": ["HTTP_X_FORWARDED_PROTO", "https"],
    }
