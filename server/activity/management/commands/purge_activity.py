from django.core.management.base import BaseCommand
from django.utils import timezone

from activity.models import ActivityEvent
from activity.services import RETENTION


class Command(BaseCommand):
    help = "Delete activity records older than the retention period (run daily)."

    def handle(self, *args, **options):
        count, _ = ActivityEvent.objects.filter(
            at__lt=timezone.now() - RETENTION
        ).delete()
        self.stdout.write(f"Deleted {count} activity record(s).")
