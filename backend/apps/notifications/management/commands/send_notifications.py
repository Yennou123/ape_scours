"""Deliver queued patient notifications."""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandParser

from apps.notifications.services import MAX_SEND_ATTEMPTS, deliver_pending


class Command(BaseCommand):
    """Send pending notifications, for cron or a systemd timer."""

    help = "Deliver pending patient notifications (email and SMS)."

    def add_arguments(self, parser: CommandParser) -> None:
        """Allow bounding one run."""
        parser.add_argument(
            "--limit",
            type=int,
            default=100,
            help=f"Maximum notices to process (attempts capped at {MAX_SEND_ATTEMPTS}).",
        )

    def handle(self, *args, **options) -> None:
        """Deliver the batch and print neutral counters."""
        stats = deliver_pending(limit=max(1, int(options["limit"])))
        self.stdout.write(
            f"sent={stats['sent']} failed={stats['failed']} pending={stats['pending']}"
        )
