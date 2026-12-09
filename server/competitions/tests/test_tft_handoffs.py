import random
from collections import defaultdict
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase

from competitions import commands
from competitions import lifecycle_commands as lifecycle
from competitions.handoff_commands import generate_next_stage_draw
from competitions.models import (
    CompetitionEntrant,
    LobbyGame,
    LobbyRotation,
    Stage,
)
from competitions.qualification import stage_qualification
from competitions.tests import test_tft_games
from competitions.tft_commands import (
    generate_tft_rotation,
    publish_tft_rotation,
    record_tft_game,
    save_tft_draw,
    tft_games_all_recorded,
    tft_qualification,
)

SEED = 2
POINTS = [128, 64, 32, 16, 8, 4, 2, 1]


class TftHandoffTests(TestCase):
    setUp = test_tft_games.TftGameTests.setUp
    _registration = test_tft_games.TftGameTests._registration
    _competition = test_tft_games.TftGameTests._competition
    _plain_tft = test_tft_games.TftGameTests._tft
    _revision = test_tft_games.TftGameTests._revision

    def _tft(self, sequence=1, **rules):
        # Powers of two: two players only tie on points with identical placements.
        return self._plain_tft(sequence, points=POINTS, **rules)

    def _save_draw(self):
        # Fixed shuffle so the scripted results (and therefore the cuts) never vary.
        with patch(
            "competitions.tft_commands.secrets.SystemRandom",
            lambda: random.Random(SEED),
        ):
            save_tft_draw(
                actor=self.actor,
                competition_id=self.competition.pk,
                expected_revision=self._revision(),
            )

    def _stage_one(self, count, final_games=1, **rules):
        """Stage 1 (published) plus a plain final TFT stage to receive the handoff."""
        self._competition(count)
        self._tft(**rules)
        self._tft(2, game_count=final_games)
        self._save_draw()
        return self._publish(1)

    def _publish(self, sequence):
        stage = self.competition.stages.get(sequence=sequence)
        commands.publish_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            stage_id=stage.pk,
            expected_revision=self._revision(),
        )
        return stage.draws.get(state="PUBLISHED")

    def _advance(self, sequence):
        stage = self.competition.stages.get(sequence=sequence)
        generate_next_stage_draw(
            actor=self.actor,
            stage_id=stage.pk,
            expected_revision=self._revision(),
        )
        return self._publish(sequence)

    @staticmethod
    def _key(index, game, salt):
        return (index * (7 + game + 3 * salt)) % 43, index

    def _record_open(self, draw, tally, salt, vary=True):
        """Script every unrecorded published game; tally points independently."""
        games = (
            LobbyGame.objects.filter(
                lobby__rotation__draw=draw,
                lobby__rotation__state=LobbyRotation.State.PUBLISHED,
                recorded_at__isnull=True,
            )
            .select_related("lobby")
            .order_by("number", "lobby__number")
        )
        points = draw.stage.tft_points
        index = {
            pk: i
            for i, pk in enumerate(
                draw.stage.competition.entrants.order_by("pk").values_list(
                    "pk", flat=True
                )
            )
        }
        for game in list(games):
            seats = list(
                game.lobby.seats.filter(vacated_at__isnull=True).select_related("entry")
            )
            seats.sort(
                key=lambda s: self._key(
                    index[s.entry.entrant_id], game.number if vary else 0, salt
                )
            )
            for i, seat in enumerate(seats):
                tally[seat.entry.entrant_id] += points[i + 8 - len(seats)]
            record_tft_game(
                actor=self.actor,
                game_id=game.pk,
                expected_revision=self._revision(),
                placements={s.pk: i for i, s in enumerate(seats, 1)},
            )

    def _play(self, draw, tally, salt=1, vary=True):
        while True:
            self._record_open(draw, tally, salt, vary)
            if tft_games_all_recorded(draw):
                return
            rotation = generate_tft_rotation(
                actor=self.actor,
                stage_id=draw.stage_id,
                expected_revision=self._revision(),
            )
            publish_tft_rotation(
                actor=self.actor,
                rotation_id=rotation.pk,
                expected_revision=self._revision(),
            )

    def _entrants(self, draw, entry_ids):
        by_pk = {e.pk: e.entrant_id for e in draw.entries.all()}
        return [by_pk[i] for i in entry_ids]

    def _top(self, tally, pool, count):
        """Independent cut: best `count` of pool by points, which must not tie."""
        ranked = sorted(pool, key=lambda e: -tally[e])
        self.assertGreater(tally[ranked[count - 1]], tally[ranked[count]])
        return ranked[:count]

    def _lobbies(self, draw):
        rotation = draw.rotations.get(state=LobbyRotation.State.PUBLISHED)
        return [
            [s.entry.entrant_id for s in lobby.seats.select_related("entry")]
            for lobby in rotation.lobbies.order_by("number")
        ]

    def test_overall_top_n(self):
        draw = self._stage_one(
            14, game_count=2, advancement_mode="OVERALL", advancement_count=8
        )
        tally = defaultdict(int)
        self._play(draw, tally)
        state = stage_qualification(draw)
        self.assertEqual(state["qualification_state"], "RESOLVED")
        qualified = self._entrants(draw, state["qualifier_entry_ids"])
        expected = self._top(tally, tally, 8)
        self.assertEqual(set(qualified), set(expected))
        self.assertEqual(
            [tally[e] for e in qualified],
            sorted((tally[e] for e in qualified), reverse=True),
        )
        self.assertEqual(state["resolution_states"], {})
        self.assertIsNone(state["block_reason"])

    def test_per_lobby_top_n_replaces_withdrawn_with_next_eligible(self):
        draw = self._stage_one(
            14, game_count=2, advancement_mode="PER_LOBBY", advancement_count=3
        )
        tally = defaultdict(int)
        self._play(draw, tally, vary=False)
        lobbies = self._lobbies(draw)
        ranked = [sorted(lobby, key=lambda e: -tally[e]) for lobby in lobbies]
        for lobby in ranked:
            self.assertGreater(tally[lobby[2]], tally[lobby[3]])
        state = stage_qualification(draw)
        qualified = self._entrants(draw, state["qualifier_entry_ids"])
        self.assertEqual(len(qualified), 6)
        for slot in range(3):
            self.assertEqual(
                set(qualified[slot * 2 : slot * 2 + 2]),
                {lobby[slot] for lobby in ranked},
            )

        CompetitionEntrant.objects.filter(pk=ranked[0][1]).update(
            status=CompetitionEntrant.Status.WITHDRAWN
        )
        state = stage_qualification(draw)
        qualified = self._entrants(draw, state["qualifier_entry_ids"])
        self.assertEqual(state["qualification_state"], "RESOLVED")
        self.assertNotIn(ranked[0][1], qualified)
        self.assertEqual(set(qualified[2:4]), {ranked[0][2], ranked[1][1]})
        self.assertEqual(set(qualified[4:6]), {ranked[0][3], ranked[1][2]})

    def test_qualification_pending_until_all_games(self):
        draw = self._stage_one(
            14, game_count=2, advancement_mode="OVERALL", advancement_count=8
        )
        self.assertEqual(stage_qualification(draw)["qualification_state"], "PENDING")
        for number in (1, 2):
            state = stage_qualification(draw)
            self.assertEqual(state["qualification_state"], "PENDING")
            self.assertEqual(state["qualifier_entry_ids"], [])
            for game in LobbyGame.objects.filter(
                lobby__rotation__draw=draw, number=number
            ):
                seats = list(game.lobby.seats.order_by("seed"))
                record_tft_game(
                    actor=self.actor,
                    game_id=game.pk,
                    expected_revision=self._revision(),
                    placements={s.pk: i for i, s in enumerate(seats, 1)},
                )
        state = stage_qualification(draw)
        self.assertEqual(state["qualification_state"], "RESOLVED")
        self.assertEqual(len(state["qualifier_entry_ids"]), 8)

    def test_non_final_stage_completes_without_champion(self):
        draw = self._stage_one(
            14, game_count=1, advancement_mode="OVERALL", advancement_count=8
        )
        self._play(draw, defaultdict(int))
        stage = draw.stage
        stage.refresh_from_db()
        self.assertEqual(stage.status, Stage.Status.COMPLETE)
        self.assertIsNone(stage.champion)
        self.assertFalse(stage.completed_without_champion)
        self.assertIsNotNone(stage.completed_at)

    def test_handoff_keeps_rank_order(self):
        draw = self._stage_one(
            14, game_count=2, advancement_mode="OVERALL", advancement_count=8
        )
        self._play(draw, defaultdict(int))
        qualified = stage_qualification(draw)["qualifier_entry_ids"]
        successor = self._advance(2)
        self.assertFalse(successor.randomized)
        self.assertEqual(
            [e.source_entry_id for e in successor.entries.order_by("seed")], qualified
        )
        rotation = successor.rotations.get(state=LobbyRotation.State.PUBLISHED)
        self.assertEqual(
            rotation.placement_method, successor.stage.tft_placement_method
        )
        self.assertEqual(
            [
                s.entry.source_entry_id
                for s in rotation.lobbies.get().seats.order_by("seed")
            ],
            qualified,
        )

    def test_handoff_blocks_when_a_lobby_cannot_fill_its_cutoff(self):
        draw = self._stage_one(
            14, game_count=2, advancement_mode="PER_LOBBY", advancement_count=3
        )
        self._play(draw, defaultdict(int))
        for entrant_id in self._lobbies(draw)[0][:5]:
            CompetitionEntrant.objects.filter(pk=entrant_id).update(
                status=CompetitionEntrant.Status.WITHDRAWN
            )
        stage = self.competition.stages.get(sequence=2)
        with self.assertRaisesMessage(ValidationError, "does not fit"):
            generate_next_stage_draw(
                actor=self.actor,
                stage_id=stage.pk,
                expected_revision=self._revision(),
            )
        self.assertFalse(stage.draws.exists())

    def _end_preview(self, draw, **kwargs):
        return lifecycle.preview_competition_end(
            actor=self.actor,
            stage_id=draw.stage_id,
            expected_revision=self._revision(),
            **kwargs,
        )

    def test_played_stage_that_cannot_fill_its_quota_can_be_ended(self):
        draw = self._stage_one(
            14, game_count=2, advancement_mode="PER_LOBBY", advancement_count=3
        )
        self._play(draw, defaultdict(int))
        with self.assertRaisesMessage(ValidationError, "still possible"):
            self._end_preview(draw)
        for entrant_id in self._lobbies(draw)[0][:5]:
            CompetitionEntrant.objects.filter(pk=entrant_id).update(
                status=CompetitionEntrant.Status.WITHDRAWN
            )
        preview = self._end_preview(draw)
        self.assertEqual(
            preview["block_reason"],
            "The earned eligible qualifiers cannot fill the locked quota.",
        )
        self.assertIsNone(preview["after"]["champion_id"])
        competition = lifecycle.apply_competition_end(
            actor=self.actor, token=preview["token"], internal_reason="Quota lost"
        )
        self.assertEqual(competition.ended_stage_id, draw.stage_id)
        self.assertIsNone(competition.ended_champion_id)

    def test_three_stage_handoff(self):
        self._competition(32)
        self._tft(game_count=2, advancement_mode="PER_LOBBY", advancement_count=2)
        self._tft(2, game_count=2, advancement_mode="OVERALL", advancement_count=6)
        self._tft(3, game_count=1)
        self._save_draw()
        first = self._publish(1)
        tally = defaultdict(int)
        self._play(first, tally, 1, vary=False)
        lobbies = self._lobbies(first)
        self.assertEqual(len(lobbies), 4)
        ranked = [sorted(lobby, key=lambda e: -tally[e]) for lobby in lobbies]
        for lobby in ranked:
            self.assertGreater(tally[lobby[1]], tally[lobby[2]])
        handoff = self._entrants(
            first, stage_qualification(first)["qualifier_entry_ids"]
        )
        self.assertEqual(set(handoff[:4]), {lobby[0] for lobby in ranked})
        self.assertEqual(set(handoff[4:]), {lobby[1] for lobby in ranked})

        second = self._advance(2)
        self.assertEqual(
            self._entrants(second, [e.pk for e in second.entries.order_by("seed")]),
            handoff,
        )
        self.assertEqual(len(self._lobbies(second)), 1)
        tally = defaultdict(int)
        self._play(second, tally, 2)
        cut = self._top(tally, handoff, 6)
        state = stage_qualification(second)
        qualified = self._entrants(second, state["qualifier_entry_ids"])
        self.assertEqual(set(qualified), set(cut))

        final = self._advance(3)
        self.assertEqual(
            self._entrants(final, [e.pk for e in final.entries.order_by("seed")]),
            qualified,
        )
        self.assertEqual(final.source_draw_id, second.pk)
        tally = defaultdict(int)
        self._play(final, tally, 3)
        final.stage.refresh_from_db()
        self.assertEqual(final.stage.status, Stage.Status.COMPLETE)
        self.assertIsNotNone(final.stage.champion_id)

    def test_crown_shaped_chain(self):
        self._competition(40)
        self._tft(
            game_count=6,
            reseed_interval=2,
            advancement_mode="OVERALL",
            advancement_count=32,
        )
        for sequence, cut in ((2, 24), (3, 16), (4, 8)):
            self._tft(
                sequence,
                game_count=2,
                advancement_mode="OVERALL",
                advancement_count=cut,
                tiebreak_preset="RIOT",
                carry_points=True,
            )
        self._tft(5, game_count=2, tiebreak_preset="RIOT", carry_points=True)
        self._save_draw()
        draw = self._publish(1)
        tally = defaultdict(int)
        survivors = [e.entrant_id for e in draw.entries.all()]
        self._play(draw, tally, 1)
        for sequence, cut in ((2, 32), (3, 24), (4, 16), (5, 8)):
            expected = self._top(tally, survivors, cut)
            qualified = self._entrants(
                draw, stage_qualification(draw)["qualifier_entry_ids"]
            )
            self.assertEqual(set(qualified), set(expected))
            self.assertEqual(
                [tally[e] for e in qualified],
                sorted((tally[e] for e in qualified), reverse=True),
            )
            draw = self._advance(sequence)
            self.assertEqual(
                self._entrants(draw, [e.pk for e in draw.entries.order_by("seed")]),
                qualified,
            )
            survivors = qualified
            self._play(draw, tally, sequence)
        self.assertEqual(len(survivors), 8)
        stage = draw.stage
        stage.refresh_from_db()
        self.assertEqual(stage.status, Stage.Status.COMPLETE)
        ranked = sorted(survivors, key=lambda e: -tally[e])
        self.assertGreater(tally[ranked[0]], tally[ranked[1]])
        self.assertEqual(stage.champion_id, ranked[0])

    def test_fingerprint_changes_on_correction_input(self):
        draw = self._stage_one(
            14, game_count=1, advancement_mode="OVERALL", advancement_count=8
        )
        self._play(draw, defaultdict(int))
        base = tft_qualification(draw)["fingerprint"]
        self.assertEqual(tft_qualification(draw)["fingerprint"], base)
        game = LobbyGame.objects.filter(lobby__rotation__draw=draw).first()
        first, second = game.lobby.seats.order_by("seed")[:2]
        placements = {r.seat_id: r.in_game_placement for r in game.placements.all()}
        swapped = {
            first.pk: placements[second.pk],
            second.pk: placements[first.pk],
        }
        corrected = tft_qualification(draw, overrides={game.pk: swapped})
        self.assertNotEqual(corrected["fingerprint"], base)
        withdrawn = tft_qualification(
            draw, entrant_statuses={first.entry.entrant_id: "WITHDRAWN"}
        )
        self.assertNotEqual(withdrawn["fingerprint"], base)
