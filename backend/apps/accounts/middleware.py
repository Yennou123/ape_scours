"""Device-session enforcement.

A revoked device row makes the next request log the session out. Activity
timestamps are refreshed at most once a minute to avoid a write per request.
"""

from __future__ import annotations

import time

from django.contrib.auth import logout as auth_logout
from django.utils import timezone, translation

from apps.accounts.language import language_for, language_from_header
from apps.accounts.models import DeviceSession
from apps.accounts.services import hash_session_key

#: Minimum delay between two last-seen writes for the same device.
TOUCH_INTERVAL_SECONDS = 60

#: Session flag remembering the last last-seen write.
SEEN_SESSION_KEY = "device_session_seen_at"


class DeviceSessionMiddleware:
    """Log out revoked sessions and refresh device activity."""

    def __init__(self, get_response) -> None:
        """Store the next middleware or view callable."""
        self.get_response = get_response

    def __call__(self, request):
        """Check the current device before the view runs."""
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            self._check_device_session(request)
        return self.get_response(request)

    def _check_device_session(self, request) -> None:
        """Enforce revocation, then record activity once a minute."""
        session_key = request.session.session_key
        if not session_key:
            return

        row = DeviceSession.objects.filter(session_key_hash=hash_session_key(session_key)).first()
        if row is None:
            # Session created before tracking existed (or by a test helper):
            # it stays valid until its natural expiry.
            return

        if row.revoked_at is not None:
            auth_logout(request)
            return

        now = time.time()
        seen = request.session.get(SEEN_SESSION_KEY)
        if isinstance(seen, (int, float)) and now - seen < TOUCH_INTERVAL_SECONDS:
            return

        DeviceSession.objects.filter(pk=row.pk).update(
            last_seen_at=timezone.now(),
            expires_at=request.session.get_expiry_date(),
        )
        request.session[SEEN_SESSION_KEY] = now


class AccountLanguageMiddleware:
    """Activate the account language, or Accept-Language for anonymous calls."""

    def __init__(self, get_response) -> None:
        """Store the next middleware or view callable."""
        self.get_response = get_response

    def __call__(self, request):
        """Render the whole request, errors included, in one language."""
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            language = language_for(user)
        else:
            language = language_from_header(request.headers.get("Accept-Language"))
        request.LANGUAGE_CODE = language
        with translation.override(language):
            return self.get_response(request)
