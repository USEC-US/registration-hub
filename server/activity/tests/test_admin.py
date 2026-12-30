from datetime import UTC, datetime

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.tests.factories import create_account
from activity.models import ActivityEvent

LIST = reverse("admin:activity_activityevent_changelist")


class ActivityAdminTests(TestCase):
    def setUp(self):
        self.superuser = create_account(
            email="admin@example.com", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.superuser)
        ActivityEvent.objects.all().delete()  # the login above
        self.first = ActivityEvent.objects.create(
            kind="login",
            at=datetime(2026, 3, 1, 5, tzinfo=UTC),
            user_id=1,
            email="player@example.com",
            ip="203.0.113.9",
        )
        self.second = ActivityEvent.objects.create(
            kind="registration_submitted",
            at=datetime(2026, 5, 1, 5, tzinfo=UTC),
            ip="2001:db8::1",
            registration_id=4321,
        )

    def found(self, **query):
        response = self.client.get(LIST, query)
        self.assertEqual(response.status_code, 200)
        return set(response.context["cl"].queryset)

    def test_superusers_can_search(self):
        for query, expected in {
            "player@example.com": {self.first},
            "203.0.113.9": {self.first},
            "2001:db8::1": {self.second},
            "4321": {self.second},
            "abc": set(),
            "": {self.first, self.second},
        }.items():
            with self.subTest(query):
                self.assertEqual(self.found(q=query), expected)

    def test_superusers_can_filter_by_date_and_kind(self):
        self.assertEqual(
            self.found(at_from="2026-02-28", at_to="2026-03-02"),
            {self.first},
        )
        self.assertEqual(
            self.found(kind__exact="registration_submitted"), {self.second}
        )

    def test_superusers_can_open_an_event(self):
        response = self.client.get(
            reverse("admin:activity_activityevent_change", args=[self.first.pk])
        )

        self.assertContains(response, "203.0.113.9")

    def test_nobody_can_add_change_or_delete(self):
        pk = self.first.pk
        change = reverse("admin:activity_activityevent_change", args=[pk])
        delete = reverse("admin:activity_activityevent_delete", args=[pk])
        add = reverse("admin:activity_activityevent_add")

        self.assertEqual(self.client.get(add).status_code, 403)
        self.assertEqual(self.client.post(change, {"email": "x"}).status_code, 403)
        self.assertEqual(self.client.post(delete, {"post": "yes"}).status_code, 403)
        self.client.post(
            LIST, {"action": "delete_selected", "_selected_action": [pk], "post": "yes"}
        )

        self.first.refresh_from_db()
        self.assertEqual(self.first.email, "player@example.com")

    def test_only_superusers_see_it(self):
        self.assertContains(self.client.get(LIST), "Activity log")

        call_command("bootstrap_organizers", verbosity=0)
        organizer = create_account(email="organizer@example.com", is_staff=True)
        organizer.groups.add(Group.objects.get(name="Organizers"))
        self.client.force_login(organizer)

        self.assertEqual(self.client.get(LIST).status_code, 403)
        self.assertNotContains(self.client.get(reverse("admin:index")), "Activity log")
