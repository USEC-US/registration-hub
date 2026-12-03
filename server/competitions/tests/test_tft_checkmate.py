from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from competitions import lifecycle_commands as lifecycle
from competitions.models import CompetitionEntrant, Stage
from competitions.stage_commands import validate_stage_plan
from competitions.tests import test_tft_corrections
from competitions.tests.test_tft import line
from competitions.tft import TftStanding, checkmate_order, checkmate_winner
from competitions.tft_commands import (
    record_tft_game,
    tft_checkmate,
    tft_standings,
    vacate_tft_seats,
)


class CheckmateRuleTests(SimpleTestCase):
    def test_reaching_the_threshold_in_a_win_is_not_checkmate(self):
        # Entry 1 wins every game: 8 after game 1, 16 after game 2, then checkmates in game 3.
        placements = line(1, (1, 1, 1)) + line(2, (2, 2, 2))
        winners = {1: 1, 2: 1, 3: 1}
        self.assertEqual(checkmate_winner(placements, winners, 10, {1, 2}), (1, 3))

    def test_checked_player_must_finish_first(self):
        placements = line(1, (1, 1, 2, 2)) + line(2, (2, 2, 1, 1))
        winners = {1: 1, 2: 1, 3: 2, 4: 2}
        # Entry 2 reaches 14 after game 2 and 21 after game 3, so game 4 checkmates.
        self.assertEqual(checkmate_winner(placements, winners, 20, {1, 2}), (2, 4))
        self.assertIsNone(checkmate_winner(placements, winners, 30, {1, 2}))

    def test_carried_points_count_from_the_first_game(self):
        carried = line(1, (1, 1), stage=1, carried=True)
        own = line(1, (1,), stage=2)
        self.assertEqual(checkmate_winner(carried + own, {1: 1}, 16, {1}), (1, 1))

    def test_ineligible_winner_is_skipped(self):
        placements = line(1, (1, 1, 1)) + line(2, (2, 2, 1))
        self.assertIsNone(checkmate_winner(placements, {1: 1, 2: 1, 3: 1}, 10, {2}))

    def test_winner_ranks_first_and_others_keep_order(self):
        rows = [
            TftStanding(e, r, 0, 0, 0, 0, (), ()) for r, e in enumerate((5, 6, 7), 1)
        ]
        ordered = checkmate_order(rows, 7)
        self.assertEqual(
            [(s.entry_id, s.rank) for s in ordered], [(7, 1), (5, 2), (6, 3)]
        )


class CheckmateStageTests(TestCase):
    _f = test_tft_corrections.TftCorrectionTests
    setUp = _f.setUp
    _registration = _f._registration
    _competition = _f._competition
    _tft = _f._plain_tft
    _revision = _f._revision
    _published = _f._published
    _seats = _f._seats
    _play = _f._play
    _game = _f._game
    _recorded = _f._recorded
    _preview = _f._preview
    _apply = _f._apply
    del _f

    def _final(self, threshold=10, games=5):
        return self._published(8, game_count=games, checkmate_threshold=threshold)

    def _entrant(self, draw, entry_id):
        return draw.entries.get(pk=entry_id).entrant_id

    def test_checkmate_wins_and_closes_the_stage(self):
        draw = self._final()
        top = self._seats(self._game(draw, 1))[0]
        self._play(draw, 1)
        self._play(draw, 2)
        stage = Stage.objects.get(pk=draw.stage_id)
        self.assertEqual(stage.status, Stage.Status.IN_PROGRESS)
        self._play(draw, 3)
        stage.refresh_from_db()
        self.assertEqual(tft_checkmate(draw), (top.entry_id, 3))
        self.assertEqual(stage.status, Stage.Status.COMPLETE)
        self.assertEqual(stage.champion_id, self._entrant(draw, top.entry_id))
        with self.assertRaisesMessage(ValidationError, "Checkmate already decided"):
            self._play(draw, 4)
        with self.assertRaisesMessage(ValidationError, "Finish viable contests"):
            lifecycle.preview_competition_end(
                actor=self.actor,
                stage_id=stage.pk,
                expected_revision=self._revision(),
            )

    def test_public_stage_reports_checked_and_checkmate(self):
        draw = self._final()
        top = self._seats(self._game(draw, 1))[0]
        for number in (1, 2, 3):
            self._play(draw, number)
        data = self.client.get(f"/api/competition-stages/{draw.stage_id}/").json()
        self.assertEqual(data["tft_rules"]["checkmate_threshold"], 10)
        rows = data["tft_standings"]
        self.assertEqual(rows[0]["entry"]["id"], top.entry_id)
        self.assertEqual(rows[0]["checkmate_game"], 3)
        self.assertEqual(
            [r["checked"] for r in rows], [r["points"] >= 10 for r in rows]
        )
        self.assertTrue(all(r["checkmate_game"] is None for r in rows[1:]))
        self.assertEqual(data["champion"]["id"], self._entrant(draw, top.entry_id))

    def test_checkmate_winner_outranks_a_points_leader(self):
        draw = self._final(threshold=8, games=3)
        seats = self._seats(self._game(draw, 1))
        self._record_order(draw, 1, seats)  # seat 0: 8, seat 1: 7
        self._record_order(draw, 2, [*seats[1:], seats[0]])  # seat 0: 9, seat 1: 15
        self._record_order(draw, 3, seats)  # checked seat 0 wins; seat 1 ends on 22
        standings = tft_standings(draw)
        points = {s.entry_id: s.points for s in standings}
        self.assertGreater(points[seats[1].entry_id], points[seats[0].entry_id])
        self.assertEqual(
            [(s.entry_id, s.rank) for s in standings[:2]],
            [(seats[0].entry_id, 1), (seats[1].entry_id, 2)],
        )
        self.assertEqual(
            Stage.objects.get(pk=draw.stage_id).champion_id,
            self._entrant(draw, seats[0].entry_id),
        )

    def test_game_cap_falls_back_to_points(self):
        draw = self._final(threshold=100, games=2)
        self._play(draw, 1)
        self._play(draw, 2)
        stage = Stage.objects.get(pk=draw.stage_id)
        self.assertIsNone(tft_checkmate(draw))
        self.assertEqual(stage.status, Stage.Status.COMPLETE)
        self.assertEqual(
            stage.champion_id, self._entrant(draw, tft_standings(draw)[0].entry_id)
        )

    def test_in_game_first_counts_in_a_short_lobby(self):
        draw = self._final(threshold=8)
        seats = self._seats(self._game(draw, 1))
        self._play(draw, 1)
        last = CompetitionEntrant.objects.get(
            pk=self._entrant(draw, seats[-1].entry_id)
        )
        last.status = CompetitionEntrant.Status.WITHDRAWN
        last.save()
        vacate_tft_seats(last, timezone.now())
        self._play(draw, 2)  # seven players: in-game 1st is recorded 2nd
        self.assertEqual(tft_checkmate(draw), (seats[0].entry_id, 2))

    def test_correction_can_undo_and_move_the_checkmate(self):
        # Before game 3 the leader has 16 and the runner-up 14: only the leader is checked.
        draw = self._final(threshold=15)
        top = self._seats(self._game(draw, 1))[0]
        for number in (1, 2, 3):
            self._play(draw, number)
        game3 = self._game(draw, 3)
        swapped = self._recorded(game3)
        swapped[0], swapped[1] = swapped[1], swapped[0]
        preview = self._preview(game3, swapped)
        self.assertIsNone(preview["impact"]["champion_after"])
        self._apply(preview)
        stage = Stage.objects.get(pk=draw.stage_id)
        self.assertEqual(stage.status, Stage.Status.IN_PROGRESS)
        self.assertIsNone(stage.champion_id)
        # Play resumes; game 4 is a checkmate for the original leader.
        self._play(draw, 4)
        self.assertEqual(tft_checkmate(draw), (top.entry_id, 4))
        # Restoring game 3 makes it the earliest checkmate again; game 4 stays recorded.
        restore = self._recorded(self._game(draw, 3))
        restore[0], restore[1] = restore[1], restore[0]
        self._apply(self._preview(self._game(draw, 3), restore))
        self.assertEqual(tft_checkmate(draw), (top.entry_id, 3))
        self.assertIsNotNone(self._game(draw, 4).recorded_at)
        self.assertEqual(
            Stage.objects.get(pk=draw.stage_id).champion_id,
            self._entrant(draw, top.entry_id),
        )

    def _record_order(self, draw, number, order):
        record_tft_game(
            actor=self.actor,
            game_id=self._game(draw, number).pk,
            expected_revision=self._revision(),
            placements={s.pk: i for i, s in enumerate(order, 1)},
        )


class CheckmateConfigTests(TestCase):
    _f = test_tft_corrections.TftCorrectionTests
    setUp = _f.setUp
    _registration = _f._registration
    _competition = _f._competition
    _tft = _f._plain_tft
    del _f

    def test_refuses_advancement_reseed_and_bad_threshold(self):
        self._competition(8)
        for overrides in (
            dict(advancement_mode="OVERALL", advancement_count=4),
            dict(reseed_interval=2),
            dict(checkmate_threshold=0),
            dict(checkmate_threshold=True),
        ):
            with self.subTest(overrides), self.assertRaises(ValidationError):
                self._tft(**{"checkmate_threshold": 20, **overrides})

    def test_needs_eight_entrants(self):
        self._competition(9)
        self._tft(checkmate_threshold=20)
        with self.assertRaisesMessage(ValidationError, "exactly 8 entrants"):
            validate_stage_plan(self.competition)

    def test_only_the_final_stage(self):
        self._competition(16)
        self._tft(checkmate_threshold=20)
        self._tft(sequence=2)
        with self.assertRaises(ValidationError):
            validate_stage_plan(self.competition)

    def test_saves_threshold(self):
        self._competition(8)
        stage = self._tft(checkmate_threshold=20)
        stage.refresh_from_db()
        self.assertEqual(stage.tft_checkmate_threshold, 20)
        validate_stage_plan(self.competition)
