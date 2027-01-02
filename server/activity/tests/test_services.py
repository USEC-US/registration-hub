import json
from contextlib import suppress

from django.contrib.auth.models import AnonymousUser
from django.db import transaction
from django.test import RequestFactory, TestCase

from accounts.tests.factories import create_account
from activity.models import ActivityEvent
from activity.services import RequestOrigin, record_activity, request_origin


class RequestOriginTests(TestCase):
    def test_origin_keeps_the_ray_id_without_the_data_center(self):
        request = RequestFactory().get(
            "/", REMOTE_ADDR="2001:db8::1", HTTP_CF_RAY="a7203c421d48f995-HKG"
        )

        self.assertEqual(
            request_origin(request), RequestOrigin("2001:db8::1", "a7203c421d48f995")
        )

    def test_unusable_addresses_and_ray_ids_are_left_empty(self):
        for address, ray in (
            ("", ""),
            ("not-an-ip", "a" * 33),
            ("fe80::1%eth0", "<script>"),
        ):
            with self.subTest(address=address, ray=ray):
                request = RequestFactory().get(
                    "/", REMOTE_ADDR=address, HTTP_CF_RAY=ray
                )
                self.assertEqual(request_origin(request), RequestOrigin())


class RecordActivityTests(TestCase):
    def test_event_is_saved_and_printed_as_one_json_line(self):
        user = create_account(email="player@example.com")

        with (
            self.assertLogs("activity", "INFO") as logs,
            self.captureOnCommitCallbacks(execute=True),
        ):
            event = record_activity(
                ActivityEvent.Kind.LOGIN,
                user=user,
                origin=RequestOrigin("203.0.113.9", "a7203c421d48f995"),
            )

        event.refresh_from_db()
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(
            json.loads(logs.records[0].getMessage()),
            {
                "activity": "login",
                "id": event.pk,
                "at": event.at.isoformat(),
                "user_id": user.pk,
                "email": "player@example.com",
                "ip": "203.0.113.9",
                "ray_id": "a7203c421d48f995",
                "registration_id": None,
            },
        )
        self.assertEqual(
            (event.kind, event.user_id, event.email, event.ip, event.ray_id),
            (
                "login",
                user.pk,
                "player@example.com",
                "203.0.113.9",
                "a7203c421d48f995",
            ),
        )
        self.assertIsNone(event.source_port)

    def test_guests_have_no_account(self):
        event = record_activity(
            ActivityEvent.Kind.REGISTRATION_SUBMITTED,
            user=AnonymousUser(),
            registration_id=7,
        )

        event.refresh_from_db()
        self.assertEqual(
            (event.user_id, event.email, event.registration_id), (None, "", 7)
        )

    def test_events_survive_account_deletion(self):
        user = create_account(email="player@example.com")
        event = record_activity(ActivityEvent.Kind.LOGIN, user=user)

        user.delete()

        event.refresh_from_db()
        self.assertEqual(event.email, "player@example.com")

    def test_a_rolled_back_event_leaves_nothing(self):
        with (
            self.assertNoLogs("activity"),
            self.captureOnCommitCallbacks(execute=True),
            suppress(RuntimeError),
            transaction.atomic(),
        ):
            record_activity(ActivityEvent.Kind.LOGIN)
            raise RuntimeError

        self.assertFalse(ActivityEvent.objects.exists())
