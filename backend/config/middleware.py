"""Security headers applied to every HTTP response.

The API serves JSON (or files) and never needs to load scripts, frames or
plugins. The Django admin keeps its own self-hosted assets, so it receives a
slightly looser policy that still forbids framing and foreign origins.
"""

from __future__ import annotations

ADMIN_CSP = (
    "default-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'"
)

API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"

PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=()"


class SecurityHeadersMiddleware:
    """Add a strict content security policy and privacy headers."""

    def __init__(self, get_response) -> None:
        """Store the next middleware or view callable."""
        self.get_response = get_response

    def __call__(self, request):
        """Set headers without overriding values chosen by a view."""
        response = self.get_response(request)
        is_admin = request.path.startswith("/admin/")
        response.setdefault("Content-Security-Policy", ADMIN_CSP if is_admin else API_CSP)
        response.setdefault("Referrer-Policy", "no-referrer")
        response.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
        return response
