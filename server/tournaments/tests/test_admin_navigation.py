from datetime import timedelta

from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.tests.factories import create_account

from competitions.forms import NewCompetitionForm
from competitions.models import Competition
from registrations.models import PaymentIntent, Registration
from tournaments.models import Game, Tournament, TournamentGame


class DivisionNamingTests(TestCase):
    def test_tournament_game_is_called_division(self):
        self.assertEqual(TournamentGame._meta.verbose_name, "division")
        self.assertEqual(TournamentGame._meta.verbose_name_plural, "divisions")

    def test_foreign_keys_to_divisions_are_labelled_division(self):
        for model in (Registration, PaymentIntent, Competition):
            with self.subTest(model=model.__name__):
                self.assertEqual(
                    model._meta.get_field("tournament_game").verbose_name, "division"
                )

    def test_new_competition_form_says_division(self):
        self.assertEqual(
            NewCompetitionForm().fields["tournament_game"].label, "Division"
        )


class TournamentOverviewPanelTests(TestCase):
    def setUp(self):
        call_command("bootstrap_organizers", verbosity=0)
        self.organizer = create_account(email="panel-org@example.com", is_staff=True)
        self.organizer.groups.add(Group.objects.get(name="Organizers"))
        self.client.force_login(self.organizer)
        self.tournament = Tournament.objects.create(name="Panel Cup", slug="panel-cup")

    def add_division(self):
        return TournamentGame.objects.create(
            tournament=self.tournament,
            game=Game.objects.create(name="Chess", slug="chess"),
            main_roster_size=1,
            registration_opens_at=timezone.now() - timedelta(days=1),
            registration_closes_at=timezone.now() + timedelta(days=1),
            fee_amount="0.00",
        )

    def change_page(self):
        return self.client.get(
            reverse("admin:tournaments_tournament_change", args=[self.tournament.pk])
        )

    def test_change_page_shows_division_row_and_next_step(self):
        division = self.add_division()
        response = self.change_page()
        self.assertContains(response, "Event overview")
        self.assertContains(response, "Create bracket")
        self.assertContains(
            response,
            reverse(
                "admin:competitions_competition_create_for_division",
                args=[division.pk],
            ),
        )
        self.assertContains(
            response,
            reverse("admin:tournaments_tournamentgame_change", args=[division.pk]),
        )

    def test_add_page_has_no_overview(self):
        response = self.client.get(reverse("admin:tournaments_tournament_add"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Event overview")

    def test_tournament_without_divisions_shows_empty_state(self):
        self.assertContains(self.change_page(), "No divisions yet. Add one below.")

    def test_organizer_without_add_competition_sees_state_not_button(self):
        Group.objects.get(name="Organizers").permissions.remove(
            Permission.objects.get(codename="add_competition")
        )
        self.add_division()
        response = self.change_page()
        self.assertContains(response, "No bracket")
        self.assertNotContains(response, "Create bracket")
