"""DRF glue for the audit log.

Access must be journalised *before* any medical data is returned. When the
write fails, the request is refused with a generic message: no partial
success, no data leak.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import APIException
from rest_framework.status import HTTP_503_SERVICE_UNAVAILABLE

from apps.audit.models import AuditLog
from apps.audit.services import record_event


class AuditUnavailable(APIException):
    """Raised when the access cannot be journalised."""

    status_code = HTTP_503_SERVICE_UNAVAILABLE
    default_detail = _("The access cannot be recorded, the request is refused.")
    default_code = "audit_unavailable"


def record_access(
    actor: Any,
    action: str,
    *,
    target_type: str = "",
    target_id: str | int = "",
) -> AuditLog:
    """Append an audit entry or refuse the request."""
    try:
        return record_event(actor, action, target_type=target_type, target_id=target_id)
    except Exception as exc:  # noqa: BLE001 - any failure must refuse the access
        raise AuditUnavailable() from exc
