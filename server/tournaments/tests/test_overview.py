from datetime import timedelta

from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.tests.factories import create_account
from competitions.models import Competition, Stage
from registrations.models import Registration
from tournaments.models import Game, Tournament, TournamentGame
from tournaments.overview import division_overview

S = Registration.Status


class DivisionOverviewTests(TestCase):
    def setUp(self):
        call_command("bootstrap_organizers", verbosity=0)
        self.now = timezone.now()
        self.organizer = create_account(email="ov-organizer@example.com", is_staff=True)
        self.organizer.groups.add(Group.objects.get(name="Organizers"))
        self.tournament = Tournament.objects.create(name="Overview Cup", slug="ov-cup")
        self.games = iter(
            Game.objects.create(name=f"Game {n}", slug=f"game-{n}") for n in range(10)
        )

    def division(self, *, opens_in_days=-1, capacity=None, statuses=()):
        division = TournamentGame.objects.create(
            tournament=self.tournament,
            game=next(self.games),
            main_roster_size=1,
            registration_opens_at=self.now + timedelta(days=opens_in_days),
            registration_closes_at=self.now + timedelta(days=opens_in_days + 3),
            registration_capacity=capacity,
            fee_amount="0.00",
        )
        for status in statuses:
            Registration.objects.create(
                tournament_game=division,
                status=status,
                fee_amount_snapshot="0.00",
                fee_currency_snapshot="VND",
            )
        return division

    def row(self, division, user=None):
        rows = division_overview([self.tournament], user or self.organizer, self.now)
        return next(r for r in rows[self.tournament.pk] if r.division == division)

    def test_waiting_registrations_come_first(self):
        division = self.division(statuses=(S.SUBMITTED, S.UNDER_REVIEW, S.APPROVED))
        step = self.row(division).next_step
        self.assertEqual(step.label, "Review registrations (2)")
        self.assertIn(f"tournament_game__id__exact={division.pk}", step.url)
        self.assertIn("status__in=SUBMITTED%2CUNDER_REVIEW", step.url)

    def test_create_bracket_once_window_opened_and_nothing_waits(self):
        division = self.division(statuses=(S.APPROVED,))
        step = self.row(division).next_step
        self.assertEqual(step.label, "Create bracket")
        self.assertEqual(
            step.url,
            reverse(
                "admin:competitions_competition_create_for_division",
                args=[division.pk],
            ),
        )

    def test_open_bracket_when_competition_exists_even_with_waiting_registrations(
        self,
    ):
        division = self.division(statuses=(S.SUBMITTED,))
        competition = Competition.objects.create(tournament_game=division)
        stage = Stage.objects.create(
            competition=competition,
            sequence=1,
            name="Final",
            format=Stage.Format.SINGLE_ELIMINATION,
            series_mode=Stage.SeriesMode.BEST_OF,
            default_series_length=3,
        )
        Competition.objects.filter(pk=competition.pk).update(
            ended_at=self.now, ended_stage=stage
        )
        row = self.row(division)
        self.assertEqual(row.bracket, "Ended")
        self.assertEqual(row.next_step.label, "Open bracket")
        self.assertEqual(
            row.next_step.url,
            reverse("admin:competitions_competition_change", args=[competition.pk]),
        )

    def test_not_open_yet_shows_note_and_no_button(self):
        row = self.row(self.division(opens_in_days=5))
        self.assertIsNone(row.next_step)
        self.assertTrue(row.note.startswith("Registration opens "))
        self.assertTrue(row.window.startswith("Opens "))
        self.assertEqual(row.bracket, "No bracket")

    def test_missing_permission_hides_button_without_falling_through(self):
        limited = create_account(email="ov-limited@example.com", is_staff=True)
        limited.groups.add(Group.objects.get(name="Organizers"))
        Group.objects.get(name="Organizers").permissions.remove(
            Permission.objects.get(codename="add_competition")
        )
        limited = type(limited).objects.get(pk=limited.pk)
        row = self.row(self.division(statuses=(S.APPROVED,)), user=limited)
        self.assertIsNone(row.next_step)

    def test_counts_capacity_window_and_edit_link(self):
        division = self.division(
            capacity=8, statuses=(S.SUBMITTED, S.APPROVED, S.APPROVED, S.REJECTED)
        )
        row = self.row(division)
        self.assertEqual((row.to_review, row.approved, row.capacity), (1, 2, 8))
        self.assertTrue(row.window.startswith("Open until "))
        self.assertEqual(
            row.edit_url,
            reverse("admin:tournaments_tournamentgame_change", args=[division.pk]),
        )

    def test_closed_window(self):
        row = self.row(self.division(opens_in_days=-10))
        self.assertEqual(row.window, "Closed")

    def bracketed_division(self):
        division = self.division(statuses=(S.APPROVED, S.SUBMITTED))
        competition = Competition.objects.create(tournament_game=division)
        Stage.objects.create(
            competition=competition,
            sequence=1,
            name="Final",
            format=Stage.Format.SINGLE_ELIMINATION,
            series_mode=Stage.SeriesMode.BEST_OF,
            default_series_length=3,
        )

    def test_query_count_is_fixed(self):
        self.division(statuses=(S.SUBMITTED,))
        self.bracketed_division()
        with CaptureQueriesContext(connection) as one:
            division_overview([self.tournament], self.organizer, self.now)
        for _ in range(3):
            self.division(statuses=(S.SUBMITTED,))
            self.bracketed_division()
        organizer = type(self.organizer).objects.get(pk=self.organizer.pk)
        with CaptureQueriesContext(connection) as many:
            division_overview([self.tournament], organizer, self.now)
        self.assertEqual(len(many), len(one))

    def test_dates_name_the_month(self):
        # "12/10/2026" reads as 12 October to day-first readers; name the month.
        division = self.division(opens_in_days=5)
        division.registration_opens_at = timezone.make_aware(
            timezone.datetime(2026, 12, 10, 12, 0)
        )
        division.registration_closes_at = division.registration_opens_at + timedelta(
            days=1
        )
        division.save()
        row = self.row(division)
        self.assertIn("Dec.", row.window)
        self.assertNotIn("12/10", row.window)
