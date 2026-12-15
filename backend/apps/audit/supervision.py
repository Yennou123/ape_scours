"""Read-only supervision queries for the super administrator (ADM-02).

Only aggregate counts and neutral audit fields leave this module: no patient
identity, no address, no medical datum.
"""

from __future__ import annotations

from datetime import timedelta

from django.db.models import Count, QuerySet
from django.utils import timezone

from apps.access.models import EmergencyAccess, ShareGrant
from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.hospitals.models import Hospital
from apps.patients.models import PatientProfile

#: Window used for the activity counters.
STATS_WINDOW = timedelta(days=30)


def filter_entries(*, action: str = "", actor_role: str = "") -> QuerySet[AuditLog]:
    """Return the audit entries matching the optional filters, newest first."""
    entries = AuditLog.objects.all()
    if action:
        entries = entries.filter(action__startswith=action)
    if actor_role:
        entries = entries.filter(actor_role=actor_role)
    return entries.order_by("-created_at", "-id")


def _counts_by(queryset: QuerySet, field: str) -> dict[str, int]:
    """Return ``{value: count}`` for one model field."""
    return {
        str(row[field]): row["total"] for row in queryset.values(field).annotate(total=Count("id"))
    }


def anonymous_stats() -> dict[str, object]:
    """Return aggregated platform counters, all anonymous."""
    since = timezone.now() - STATS_WINDOW
    users = _counts_by(User.objects.all(), "role")
    hospitals = _counts_by(Hospital.objects.all(), "status")

    return {
        "window_days": STATS_WINDOW.days,
        "users": {role: users.get(role, 0) for role in User.Role.values},
        "patient_profiles": PatientProfile.objects.count(),
        "hospitals": {status: hospitals.get(status, 0) for status in Hospital.Status.values},
        "emergency_accesses": EmergencyAccess.objects.filter(started_at__gte=since).count(),
        "active_shares": ShareGrant.objects.filter(
            revoked_at__isnull=True,
            expires_at__gt=timezone.now(),
        ).count(),
        "audit_entries": AuditLog.objects.count(),
    }
