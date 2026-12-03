from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from competitions import commands, lifecycle_commands as lifecycle
from competitions.command_support import _persist_stage_draw
from competitions.models import (
    ChangeSet,
    CompetitionEntrant,
    GamePlacement,
    LobbyGame,
    LobbyRotation,
    Stage,
    StageDraw,
)
from competitions.tests import test_commands
from competitions.tests import test_tft_plan
from competitions.tft_commands import record_tft_game, tft_standings
from competitions.tft_commands import tft_pool_draws


class TftGameTests(TestCase):
    setUp = test_commands.CompetitionCommandTests.setUp
    _registration = test_commands.CompetitionCommandTests._registration
    _competition = test_tft_plan.TftPlanTests._competition
    _tft = test_tft_plan.TftPlanTests._tft

    def _revision(self):
        self.competition.refresh_from_db()
        return self.competition.revision

    def _published(self, count, **tft):
        from competitions.tft_commands import save_tft_draw

        self._competition(count)
        self._tft(**tft)
        save_tft_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            expected_revision=self._revision(),
        )
        return commands.publish_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            expected_revision=self._revision(),
        )

    def _game(self, draw, number, lobby=1):
        return LobbyGame.objects.get(
            lobby__rotation__draw=draw, lobby__number=lobby, number=number
        )

    def _seats(self, game):
        return list(game.lobby.seats.filter(vacated_at__isnull=True).order_by("seed"))

    def _record(self, game, order=None, revision=None):
        """Seat order, best first; default is seed order."""
        seats = order or self._seats(game)
        return record_tft_game(
            actor=self.actor,
            game_id=game.pk,
            expected_revision=self._revision() if revision is None else revision,
            placements={s.pk: place for place, s in enumerate(seats, 1)},
        )

    def _play(self, draw, number, reverse=False):
        for game in LobbyGame.objects.filter(lobby__rotation__draw=draw, number=number):
            seats = self._seats(game)
            self._record(game, seats[::-1] if reverse else seats)

    def test_record_shifts_short_lobby(self):
        draw = self._published(14)
        game = self._game(draw, 1)
        seats = self._seats(game)
        self.assertEqual(len(seats), 7)
        self._record(game)
        standing = {s.entry_id: s for s in tft_standings(draw)}[seats[0].entry_id]
        self.assertEqual(standing.placements[0], 2)
        self.assertEqual(standing.points, 7)
        game.refresh_from_db()
        self.assertIsNotNone(game.recorded_at)
        change = ChangeSet.objects.filter(kind="tft_game_recorded").get()
        self.assertEqual(
            change.public_data,
            {
                "kind": "tft_game_recorded",
                "stage_id": draw.stage_id,
                "lobby_number": 1,
                "game_number": 1,
                "placements": [
                    {"entrant_id": s.entry.entrant_id, "recorded": place + 2}
                    for place, s in enumerate(seats)
                ],
            },
        )

    def test_rejects_wrong_seat_set_duplicate_and_gap(self):
        draw = self._published(14)
        game = self._game(draw, 1)
        seats = self._seats(game)
        good = {s.pk: i for i, s in enumerate(seats, 1)}
        cases = {
            "missing seat": {k: v for k, v in good.items() if k != seats[0].pk},
            "duplicate": {**good, seats[1].pk: 1},
            "gap": {**good, seats[0].pk: 8},
            "bool": {**good, seats[0].pk: True},
            "zero": {**good, seats[0].pk: 0},
            "foreign seat": {**good, 999999: 7},
        }
        for name, placements in cases.items():
            with self.subTest(name), self.assertRaises(ValidationError):
                record_tft_game(
                    actor=self.actor,
                    game_id=game.pk,
                    expected_revision=self._revision(),
                    placements=placements,
                )
        seats[-1].vacated_at = timezone.now()
        seats[-1].save()
        with self.assertRaises(ValidationError):
            record_tft_game(
                actor=self.actor,
                game_id=game.pk,
                expected_revision=self._revision(),
                placements=good,
            )
        self.assertFalse(GamePlacement.objects.exists())

    def test_rejects_out_of_order_game(self):
        draw = self._published(14)
        with self.assertRaises(ValidationError):
            self._record(self._game(draw, 2))
        self._record(self._game(draw, 1))
        self._record(self._game(draw, 2))

    def test_rejects_draft_rotation_game(self):
        from competitions.tft_commands import save_tft_draw

        self._competition(14)
        self._tft()
        draw = save_tft_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            expected_revision=self._revision(),
        )
        with self.assertRaises(ValidationError):
            self._record(self._game(draw, 1))
        self.assertFalse(GamePlacement.objects.exists())

    def test_rejects_already_recorded_and_unknown_game(self):
        draw = self._published(14)
        game = self._game(draw, 1)
        self._record(game)
        with self.assertRaises(ValidationError):
            self._record(game)
        with self.assertRaises(ValidationError):
            record_tft_game(
                actor=self.actor,
                game_id=999999,
                expected_revision=self._revision(),
                placements={},
            )

    def test_double_submit_fails_on_revision(self):
        draw = self._published(14)
        game = self._game(draw, 1)
        stale = self._revision()
        self._record(game, revision=stale)
        with self.assertRaises(ValidationError):
            self._record(game, revision=stale)
        self.assertEqual(GamePlacement.objects.filter(game=game).count(), 7)

    def test_custom_points_table(self):
        draw = self._published(6, points=[10, 8, 6, 4, 3, 2, 1, 0])
        self._record(self._game(draw, 1))
        self.assertEqual(
            sorted(s.points for s in tft_standings(draw)), [0, 1, 2, 3, 4, 6]
        )

    def test_carried_standings(self):
        self._competition(14)
        stage1 = self._tft(
            game_count=2, advancement_mode="OVERALL", advancement_count=8
        )
        stage2 = self._tft(2, game_count=2, carry_points=True)
        from competitions.tft_commands import save_tft_draw

        draw1 = save_tft_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            expected_revision=self._revision(),
        )
        draw1 = commands.publish_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            expected_revision=self._revision(),
        )
        self._play(draw1, 1)
        self._play(draw1, 2)
        stage1.refresh_from_db()
        self.assertEqual(stage1.status, Stage.Status.COMPLETE)
        standings1 = tft_standings(draw1)
        entries = {e.pk: e for e in draw1.entries.all()}
        top = standings1[:8]
        qualifiers = [entries[s.entry_id].entrant_id for s in top]
        draw2 = _persist_stage_draw(
            stage2,
            qualifiers,
            randomized=False,
            source_draw=draw1,
            source_fingerprint="handoff",
            source_entries={entries[s.entry_id].entrant_id: s.entry_id for s in top},
        )
        now = timezone.now()
        draw2.state = StageDraw.State.PUBLISHED
        draw2.published_at = now
        draw2.save()
        draw2.rotations.update(state=LobbyRotation.State.PUBLISHED, published_at=now)
        self.assertEqual(tft_pool_draws(draw2), [draw1, draw2])
        self.assertEqual(tft_pool_draws(draw1), [draw1])

        before = tft_standings(draw2)
        self.assertEqual(len(before), 8)
        by_entrant = {entries[s.entry_id].entrant_id: s for s in standings1}
        entries2 = {e.pk: e.entrant_id for e in draw2.entries.all()}
        for row in before:
            self.assertEqual(
                row.carried_points, by_entrant[entries2[row.entry_id]].points
            )
            self.assertEqual(row.points, row.carried_points)
        self._play(draw2, 1)
        after = {entries2[s.entry_id]: s for s in tft_standings(draw2)}
        self.assertEqual(set(after), set(qualifiers))
        # Stage 2 is the last game block, one lobby of 8: best seed won.
        winner = after[qualifiers[0]]
        self.assertEqual(winner.points, by_entrant[qualifiers[0]].points + 8)
        self.assertEqual(winner.carried_points, by_entrant[qualifiers[0]].points)
        self.assertEqual(len(winner.placements), 4)

    def test_stage_in_progress_then_complete_with_champion(self):
        draw = self._published(6, game_count=2)
        stage = draw.stage
        stage.refresh_from_db()
        self.assertEqual(stage.status, Stage.Status.READY)
        self._play(draw, 1)
        stage.refresh_from_db()
        self.assertEqual(stage.status, Stage.Status.IN_PROGRESS)
        self.assertIsNone(stage.champion)
        self._play(draw, 2)
        stage.refresh_from_db()
        leader = tft_standings(draw)[0]
        self.assertEqual(stage.status, Stage.Status.COMPLETE)
        self.assertEqual(
            stage.champion_id, draw.entries.get(pk=leader.entry_id).entrant_id
        )
        self.assertIsNotNone(stage.completed_at)

    def test_non_final_stage_completes_without_champion(self):
        self._competition(14)
        self._tft(game_count=1, advancement_mode="OVERALL", advancement_count=8)
        self._tft(2, game_count=1, carry_points=True)
        from competitions.tft_commands import save_tft_draw

        save_tft_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            expected_revision=self._revision(),
        )
        draw = commands.publish_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            expected_revision=self._revision(),
        )
        self._play(draw, 1)
        stage = draw.stage
        stage.refresh_from_db()
        self.assertEqual(stage.status, Stage.Status.COMPLETE)
        self.assertIsNone(stage.champion)
        self.assertFalse(stage.completed_without_champion)

    def test_withdrawn_leader_not_champion(self):
        draw = self._published(6, game_count=1)
        leader = draw.entries.get(seed=1).entrant
        runner_up = draw.entries.get(seed=2).entrant
        leader.status = CompetitionEntrant.Status.WITHDRAWN
        leader.save()
        self._play(draw, 1)
        stage = draw.stage
        stage.refresh_from_db()
        self.assertEqual(stage.status, Stage.Status.COMPLETE)
        self.assertEqual(stage.champion_id, runner_up.pk)

    def test_unapproved_registration_leader_not_champion(self):
        draw = self._published(6, game_count=2)
        leader = draw.entries.get(seed=1).entrant
        runner_up = draw.entries.get(seed=2).entrant
        registration = leader.registration
        registration.status = "REJECTED"
        registration.save()
        self._play(draw, 1)
        preview = lifecycle.preview_competition_end(
            actor=self.actor,
            stage_id=draw.stage_id,
            expected_revision=self._revision(),
            award_sole_survivor=True,
        )
        self.assertEqual(preview["after"]["champion_id"], runner_up.pk)
        self._play(draw, 2)
        stage = draw.stage
        stage.refresh_from_db()
        self.assertEqual(stage.champion_id, runner_up.pk)

    def test_competition_end_offers_standings_leader(self):
        draw = self._published(6, game_count=2)
        self._play(draw, 1)
        leader = draw.entries.get(seed=1).entrant
        stage = draw.stage
        preview = lifecycle.preview_competition_end(
            actor=self.actor,
            stage_id=stage.pk,
            expected_revision=self._revision(),
            award_sole_survivor=True,
        )
        self.assertEqual(preview["after"]["champion_id"], leader.pk)
        competition = lifecycle.apply_competition_end(
            actor=self.actor, token=preview["token"], internal_reason="Stopped"
        )
        self.assertEqual(competition.ended_champion_id, leader.pk)
        reopen = lifecycle.preview_competition_reopen(
            actor=self.actor,
            competition_id=competition.pk,
            expected_revision=self._revision(),
        )
        lifecycle.apply_competition_reopen(
            actor=self.actor,
            token=reopen["token"],
            internal_reason="Resume",
            confirm_resets=True,
        )
        competition.refresh_from_db()
        self.assertIsNone(competition.ended_at)

    def test_ending_before_any_game_offers_no_champion(self):
        draw = self._published(6, game_count=2)
        preview = lifecycle.preview_competition_end(
            actor=self.actor,
            stage_id=draw.stage_id,
            expected_revision=self._revision(),
        )
        self.assertIsNone(preview["after"]["champion_id"])
        with self.assertRaises(ValidationError):
            lifecycle.preview_competition_end(
                actor=self.actor,
                stage_id=draw.stage_id,
                expected_revision=self._revision(),
                award_sole_survivor=True,
            )

    def test_completed_final_stage_cannot_be_ended(self):
        draw = self._published(6, game_count=1)
        self._play(draw, 1)
        with self.assertRaises(ValidationError):
            lifecycle.preview_competition_end(
                actor=self.actor,
                stage_id=draw.stage_id,
                expected_revision=self._revision(),
            )

    def test_resaving_draft_supersedes_old_rotation(self):
        from competitions.tft_commands import save_tft_draw

        self._competition(12)
        self._tft()
        kwargs = dict(actor=self.actor, competition_id=self.competition.pk)
        first = save_tft_draw(**kwargs, expected_revision=self._revision())
        second = save_tft_draw(**kwargs, expected_revision=self._revision())
        self.assertEqual(
            list(first.rotations.values_list("state", flat=True)), ["SUPERSEDED"]
        )
        self.assertEqual(
            list(second.rotations.values_list("state", flat=True)), ["DRAFT"]
        )
