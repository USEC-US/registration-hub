from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from activity.models import ActivityEvent


class PurgeActivityTests(TestCase):
    def test_only_events_older_than_400_days_are_deleted(self):
        edge = timezone.now() - timedelta(days=400)
        _old, kept = (
            ActivityEvent.objects.create(kind="login", at=edge + offset)
            for offset in (timedelta(minutes=-1), timedelta(minutes=1))
        )
        output = StringIO()

        call_command("purge_activity", stdout=output)

        self.assertEqual(list(ActivityEvent.objects.all()), [kept])
        self.assertEqual(output.getvalue(), "Deleted 1 activity record(s).\n")
