"""Unprivileged operational endpoints."""

from __future__ import annotations

from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET


@require_GET
def health(request: HttpRequest) -> JsonResponse:
    """Liveness probe: no authentication, no data, read-only."""
    return JsonResponse({"status": "ok"})
