"""Create an encrypted PostgreSQL backup."""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from apps.backups.services import BackupError, create_backup


class Command(BaseCommand):
    """Dump, encrypt, store locally and optionally upload offsite."""

    help = "Create an encrypted PostgreSQL backup and optionally upload it offsite."

    def handle(self, *args, **options) -> None:
        """Run one backup and print neutral counters only."""
        try:
            info = create_backup()
        except BackupError as exc:
            raise CommandError(str(exc)) from exc
        uploaded = "true" if info["uploaded"] else "false"
        self.stdout.write(
            f"backup={info['name']} bytes={info['size']} "
            f"uploaded={uploaded} pruned={info['pruned']}"
        )
