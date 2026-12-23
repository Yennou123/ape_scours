"""Enforce the append-only audit log at database level (PostgreSQL)."""

from __future__ import annotations

from django.db import migrations

TRIGGER_FUNCTION = """
CREATE OR REPLACE FUNCTION audit_auditlog_append_only()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_auditlog is append-only'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql
"""

TRIGGER = """
CREATE TRIGGER audit_auditlog_append_only_trigger
BEFORE UPDATE OR DELETE ON audit_auditlog
FOR EACH ROW EXECUTE FUNCTION audit_auditlog_append_only()
"""


def enable_append_only(apps, schema_editor) -> None:
    """Install the trigger refusing UPDATE and DELETE on PostgreSQL."""
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(TRIGGER_FUNCTION)
    schema_editor.execute(TRIGGER)


def disable_append_only(apps, schema_editor) -> None:
    """Drop the trigger and its function on PostgreSQL."""
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        "DROP TRIGGER IF EXISTS audit_auditlog_append_only_trigger ON audit_auditlog"
    )
    schema_editor.execute("DROP FUNCTION IF EXISTS audit_auditlog_append_only()")


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(enable_append_only, disable_append_only),
    ]
