from datetime import timedelta

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils.http import urlencode
from django.utils import timezone

from accounts.tests.factories import create_account
from config.admin_navigation import REGISTRATIONS_TO_REVIEW_QUERY, registrations_badge
from registrations.models import Registration
from tournaments.models import Game, Tournament, TournamentGame


def make_registrations(*statuses):
    division = TournamentGame.objects.create(
        tournament=Tournament.objects.create(name="Nav Cup", slug="nav-cup"),
        game=Game.objects.create(name="Valorant", slug="valorant"),
        main_roster_size=5,
        registration_opens_at=timezone.now() - timedelta(days=1),
        registration_closes_at=timezone.now() + timedelta(days=1),
        fee_amount="0.00",
    )
    for status in statuses:
        Registration.objects.create(
            tournament_game=division,
            status=status,
            fee_amount_snapshot="0.00",
            fee_currency_snapshot="VND",
        )


class SidebarTests(TestCase):
    def setUp(self):
        call_command("bootstrap_organizers", verbosity=0)
        self.organizer = create_account(
            email="nav-organizer@example.com", is_staff=True
        )
        self.organizer.groups.add(Group.objects.get(name="Organizers"))
        self.superuser = create_account(
            email="nav-admin@example.com", is_staff=True, is_superuser=True
        )

    def sidebar_html(self, user):
        # Any admin page renders the sidebar; the Games list has no model list.
        self.client.force_login(user)
        return self.client.get(
            reverse("admin:tournaments_game_changelist")
        ).content.decode()

    def test_organizer_sees_event_and_settings_items_but_not_access(self):
        html = self.sidebar_html(self.organizer)
        for name in (
            "tournaments_tournament",
            "registrations_registration",
            "competitions_competition",
            "registrations_paymentsettings",
            "tournaments_game",
            "registrations_bank",
            "registrations_paymentattempt",
        ):
            with self.subTest(name=name):
                self.assertIn(reverse(f"admin:{name}_changelist"), html)
        self.assertNotIn(reverse("admin:accounts_user_changelist"), html)
        self.assertNotIn(reverse("admin:auth_group_changelist"), html)
        self.assertNotIn(reverse("admin:accounts_institution_changelist"), html)

    def test_superuser_sees_access_items(self):
        html = self.sidebar_html(self.superuser)
        self.assertIn(reverse("admin:accounts_user_changelist"), html)
        self.assertIn(reverse("admin:auth_group_changelist"), html)
        self.assertIn(reverse("admin:accounts_institution_changelist"), html)

    def test_division_list_is_not_in_sidebar_but_still_opens(self):
        url = reverse("admin:tournaments_tournamentgame_changelist")
        self.assertNotIn(f'href="{url}"', self.sidebar_html(self.superuser))
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_staff_outside_organizers_sees_no_event_items(self):
        outsider = create_account(email="nav-outsider@example.com", is_staff=True)
        # The home page renders for any staff user, unlike the Games list (403).
        self.client.force_login(outsider)
        response = self.client.get(reverse("admin:index"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertNotIn(reverse("admin:tournaments_tournament_changelist"), html)
        self.assertNotIn(reverse("admin:registrations_registration_changelist"), html)


class RegistrationsBadgeTests(TestCase):
    def setUp(self):
        self.request = RequestFactory().get("/admin/")
        self.request.user = create_account(
            email="badge-admin@example.com", is_staff=True, is_superuser=True
        )

    def test_badge_counts_submitted_and_under_review_only(self):
        make_registrations(
            Registration.Status.SUBMITTED,
            Registration.Status.UNDER_REVIEW,
            Registration.Status.APPROVED,
            Registration.Status.REJECTED,
        )
        self.assertEqual(registrations_badge(self.request), 2)

    def test_badge_is_none_when_nothing_waits(self):
        make_registrations(Registration.Status.APPROVED)
        self.assertIsNone(registrations_badge(self.request))

    def test_review_filter_is_visible_and_clearable(self):
        # A hidden URL filter made "Approved" show an empty list with no way out.
        make_registrations(
            Registration.Status.SUBMITTED,
            Registration.Status.UNDER_REVIEW,
            Registration.Status.APPROVED,
        )
        self.client.force_login(self.request.user)
        response = self.client.get(
            reverse("admin:registrations_registration_changelist")
            + "?"
            + urlencode(REGISTRATIONS_TO_REVIEW_QUERY)
        )
        self.assertEqual(response.status_code, 200)
        changelist = response.context["cl"]
        self.assertEqual(changelist.result_count, 2)
        self.assertTrue(changelist.has_active_filters)
