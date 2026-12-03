from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from competitions.models import Competition, Stage
from competitions.status import bracket_state
from tournaments.models import Game, Tournament, TournamentGame


class BracketStateTests(TestCase):
    def setUp(self):
        division = TournamentGame.objects.create(
            tournament=Tournament.objects.create(name="Cup", slug="cup"),
            game=Game.objects.create(name="Chess", slug="chess"),
            main_roster_size=1,
            registration_opens_at=timezone.now() - timedelta(days=2),
            registration_closes_at=timezone.now() - timedelta(days=1),
            fee_amount="0.00",
        )
        self.competition = Competition.objects.create(tournament_game=division)

    def _stage(self, sequence, name, status):
        complete = status == Stage.Status.COMPLETE
        return Stage.objects.create(
            competition=self.competition,
            sequence=sequence,
            name=name,
            format=Stage.Format.SINGLE_ELIMINATION,
            series_mode=Stage.SeriesMode.BEST_OF,
            default_series_length=3,
            status=status,
            published_at=None if status == Stage.Status.DRAFT else timezone.now(),
            completed_at=timezone.now() if complete else None,
            completed_without_champion=complete,
        )

    def test_none_is_no_bracket(self):
        self.assertEqual(bracket_state(None), "No bracket")

    def test_ended_wins_over_stage_status(self):
        stage = self._stage(1, "Final", Stage.Status.IN_PROGRESS)
        Competition.objects.filter(pk=self.competition.pk).update(
            ended_at=timezone.now(), ended_stage=stage
        )
        self.competition.refresh_from_db()
        self.assertEqual(bracket_state(self.competition), "Ended")

    def test_no_stages_is_not_set_up(self):
        self.assertEqual(bracket_state(self.competition), "Not set up")

    def test_single_stage_shows_plain_status(self):
        self._stage(1, "Final", Stage.Status.READY)
        self.assertEqual(bracket_state(self.competition), "Ready")

    def test_first_unfinished_stage_named_when_multi_stage(self):
        self._stage(1, "Groups", Stage.Status.COMPLETE)
        self._stage(2, "Playoffs", Stage.Status.IN_PROGRESS)
        self.assertEqual(bracket_state(self.competition), "Playoffs · In progress")

    def test_all_stages_complete_is_complete(self):
        self._stage(1, "Groups", Stage.Status.COMPLETE)
        self._stage(2, "Playoffs", Stage.Status.COMPLETE)
        self.assertEqual(bracket_state(self.competition), "Complete")

    def test_prefetched_stages_need_no_queries(self):
        self._stage(1, "Groups", Stage.Status.COMPLETE)
        self._stage(2, "Playoffs", Stage.Status.DRAFT)
        competition = Competition.objects.prefetch_related("stages").get(
            pk=self.competition.pk
        )
        with self.assertNumQueries(0):
            self.assertEqual(bracket_state(competition), "Playoffs · Draft")
