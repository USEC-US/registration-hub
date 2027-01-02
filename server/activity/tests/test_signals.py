from unittest.mock import patch

from django.db import DatabaseError
from django.test import TestCase
from django.urls import reverse

from accounts.tests.factories import create_account
from activity.models import ActivityEvent


class SignInActivityTests(TestCase):
    def setUp(self):
        self.admin = create_account(
            email="admin@example.com", is_staff=True, is_superuser=True
        )

    def sign_in(self, password="strong-password", **extra):
        return self.client.post(
            reverse("admin:login"),
            {"username": self.admin.email, "password": password},
            **extra,
        )

    def test_admin_password_login_and_logout_are_recorded(self):
        self.sign_in(REMOTE_ADDR="203.0.113.9", HTTP_CF_RAY="aaaa-HKG")
        self.client.post(
            reverse("admin:logout"), REMOTE_ADDR="203.0.113.9", HTTP_CF_RAY="bbbb-HKG"
        )

        self.assertEqual(
            list(
                ActivityEvent.objects.order_by("pk").values_list(
                    "kind", "user_id", "ip", "ray_id"
                )
            ),
            [
                ("login", self.admin.pk, "203.0.113.9", "aaaa"),
                ("logout", self.admin.pk, "203.0.113.9", "bbbb"),
            ],
        )

    def test_a_wrong_password_is_not_a_login(self):
        self.sign_in(password="wrong")

        self.assertFalse(ActivityEvent.objects.exists())

    def test_people_can_still_sign_in_and_out_when_recording_fails(self):
        with (
            patch("activity.services.record_activity", side_effect=DatabaseError),
            self.assertLogs("django.request", "ERROR") as logs,
        ):
            self.sign_in()
            self.assertIn("_auth_user_id", self.client.session)
            self.client.post(reverse("admin:logout"))

        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(len(logs.records), 2)
