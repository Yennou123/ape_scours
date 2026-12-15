"""Super administrator supervision endpoints (ADM-02).

Every read is journalled before the response, and no endpoint exposes a
patient identity or a medical datum.
"""

from __future__ import annotations

from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.accounts.permissions import IsSuperAdmin
from apps.audit.api import record_access
from apps.audit.models import AuditLog
from apps.audit.services import verify_chain
from apps.audit.supervision import anonymous_stats, filter_entries


class SuperAuditLogPagination(PageNumberPagination):
    """Bounded pagination for the global audit log."""

    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200


def _describe_entry(entry: AuditLog) -> dict[str, object]:
    """Serialise an audit entry without its metadata."""
    return {
        "id": entry.pk,
        "created_at": entry.created_at.isoformat(),
        "actor_id": entry.actor_id,
        "actor_role": entry.actor_role,
        "action": entry.action,
        "target_type": entry.target_type,
        "target_id": entry.target_id,
    }


class SuperAuditLogView(APIView):
    """Super administrator: read the global, append-only audit log."""

    permission_classes = [IsSuperAdmin]
    pagination_class = SuperAuditLogPagination

    def get(self, request: Request) -> Response:
        """Return the whole chain, newest first, with optional filters."""
        actor_role = request.query_params.get("actor_role", "").strip()
        if actor_role and actor_role not in User.Role.values:
            raise DRFValidationError({"actor_role": _("Unknown role.")})

        record_access(
            request.user,
            "admin.audit.read",
            target_type="audit_log",
        )

        entries = filter_entries(
            action=request.query_params.get("action", "").strip(),
            actor_role=actor_role,
        )
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(entries, request, view=self)
        return paginator.get_paginated_response([_describe_entry(entry) for entry in page])


class SuperAuditVerifyView(APIView):
    """Super administrator: ask whether the hash chain is intact."""

    permission_classes = [IsSuperAdmin]

    def get(self, request: Request) -> Response:
        """Recompute the chain and report the first breach, if any."""
        record_access(
            request.user,
            "admin.audit.verified",
            target_type="audit_log",
        )

        breach = verify_chain()
        return Response(
            {
                "valid": breach is None,
                "breach": (
                    None
                    if breach is None
                    else {"entry_id": breach.entry_id, "reason": breach.reason}
                ),
            }
        )


class SuperStatsView(APIView):
    """Super administrator: anonymous platform statistics."""

    permission_classes = [IsSuperAdmin]

    def get(self, request: Request) -> Response:
        """Return aggregate counters only, never an identity."""
        record_access(
            request.user,
            "admin.stats.read",
            target_type="audit_log",
        )
        return Response(anonymous_stats())
