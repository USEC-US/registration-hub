from datetime import timedelta

from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.tests.factories import create_account
from registrations.models import PaymentAttempt, Registration
from tournaments.models import Game, Tournament, TournamentGame

S = Registration.Status


class DashboardTests(TestCase):
    def setUp(self):
        call_command("bootstrap_organizers", verbosity=0)
        self.organizer = create_account(email="dash-org@example.com", is_staff=True)
        self.organizer.groups.add(Group.objects.get(name="Organizers"))
        self.client.force_login(self.organizer)
        now = timezone.now()
        self.tournament = Tournament.objects.create(
            name="Dash Cup",
            slug="dash-cup",
            starts_at=now + timedelta(days=3),
            ends_at=now + timedelta(days=4),
        )
        self.division = TournamentGame.objects.create(
            tournament=self.tournament,
            game=Game.objects.create(name="Chess", slug="chess"),
            main_roster_size=1,
            registration_opens_at=now - timedelta(days=1),
            registration_closes_at=now + timedelta(days=1),
            fee_amount="50000.00",
        )

    def registration(self, status, fee="0.00"):
        return Registration.objects.create(
            tournament_game=self.division,
            status=status,
            fee_amount_snapshot=fee,
            fee_currency_snapshot="VND",
        )

    def attention(self):
        response = self.client.get(reverse("admin:index"))
        return {item["label"]: item["count"] for item in response.context["attention"]}

    @override_settings(IN_APP_PAYMENTS_ENABLED=True)
    def test_attention_splits_under_review_by_payment(self):
        self.registration(S.SUBMITTED)
        self.registration(S.UNDER_REVIEW, fee="50000.00")
        self.registration(S.UNDER_REVIEW)
        self.registration(S.APPROVED)
        self.assertEqual(
            self.attention(),
            {
                "New registrations to review": 1,
                "Under review, waiting on payment": 1,
                "Under review, ready to decide": 1,
            },
        )

    def test_verified_payment_counts_as_ready(self):
        registration = self.registration(S.UNDER_REVIEW, fee="50000.00")
        PaymentAttempt.objects.create(
            registration=registration,
            method=PaymentAttempt.Method.MANUAL_PROOF,
            status=PaymentAttempt.Status.VERIFIED,
            amount="50000.00",
            currency="VND",
        )
        self.assertEqual(self.attention(), {"Under review, ready to decide": 1})

    def test_ended_tournaments_are_not_listed(self):
        Tournament.objects.create(
            name="Old Cup",
            slug="old-cup",
            starts_at=timezone.now() - timedelta(days=10),
            ends_at=timezone.now() - timedelta(days=9),
        )
        undated = Tournament.objects.create(name="Undated Cup", slug="undated-cup")
        response = self.client.get(reverse("admin:index"))
        listed = [tournament for tournament, _ in response.context["events"]]
        self.assertEqual(listed, [self.tournament, undated])

    def test_index_renders_sections_and_empty_state(self):
        response = self.client.get(reverse("admin:index"))
        self.assertContains(response, "Needs attention")
        self.assertContains(response, "Nothing needs attention right now.")
        self.assertContains(response, "Current and upcoming events")
        self.assertContains(response, "Build a new event")
        self.assertContains(response, "Dash Cup")
        self.assertContains(response, reverse("admin:tournaments_tournament_add"))

    def test_staff_outside_organizers_sees_no_counts_or_events(self):
        self.registration(S.SUBMITTED)
        outsider = create_account(email="dash-outsider@example.com", is_staff=True)
        self.client.force_login(outsider)
        response = self.client.get(reverse("admin:index"))
        self.assertEqual(response.context["attention"], [])
        self.assertEqual(response.context["events"], [])
        self.assertNotContains(response, "Dash Cup")
        self.assertTrue(
            all(step["url"] is None for step in response.context["build_steps"])
        )

    def test_create_tournament_step_needs_add_permission(self):
        Group.objects.get(name="Organizers").permissions.remove(
            Permission.objects.get(codename="add_tournament")
        )
        response = self.client.get(reverse("admin:index"))
        steps = {step["label"]: step["url"] for step in response.context["build_steps"]}
        self.assertIsNone(steps["Create the tournament and its divisions"])
        self.assertNotContains(response, reverse("admin:tournaments_tournament_add"))
