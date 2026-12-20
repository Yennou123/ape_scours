"""Restore the PostgreSQL database from an encrypted backup."""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from apps.backups.services import BackupError, restore_database


class Command(BaseCommand):
    """Destructive restore: requires an explicit confirmation flag."""

    help = "Restore the PostgreSQL database from an encrypted backup."

    def add_arguments(self, parser) -> None:
        """Require the backup path and explicit confirmation."""
        parser.add_argument("backup", help="Path to an .dump.enc backup file.")
        parser.add_argument(
            "--confirm",
            action="store_true",
            help="Required: overwrite the current database contents.",
        )

    def handle(self, *args, **options) -> None:
        """Check confirmation, then decrypt and restore."""
        if not options["confirm"]:
            raise CommandError("Refusing to restore without --confirm.")
        try:
            restore_database(options["backup"])
        except BackupError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write("restore completed")
