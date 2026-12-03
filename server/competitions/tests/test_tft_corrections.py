from collections import defaultdict

from django.core.exceptions import ValidationError
from django.test import TestCase

from competitions.handoff_commands import generate_next_stage_draw
from competitions.models import (
    ChangeSet,
    GamePlacement,
    LobbyGame,
    LobbyRotation,
    StageDraw,
)
from competitions.tests import test_tft_handoffs, test_tft_rotations
from competitions.tft import standings_fingerprint
from competitions.tft_commands import (
    apply_tft_correction,
    generate_tft_rotation,
    preview_tft_correction,
    publish_tft_rotation,
    record_tft_game,
    review_tft_correction,
    tft_qualification,
    tft_standings,
)


class TftCorrectionTests(TestCase):
    setUp = test_tft_rotations.TftRotationTests.setUp
    _registration = test_tft_rotations.TftRotationTests._registration
    _competition = test_tft_rotations.TftRotationTests._competition
    _plain_tft = test_tft_rotations.TftRotationTests._tft
    _tft = test_tft_handoffs.TftHandoffTests._tft
    _revision = test_tft_rotations.TftRotationTests._revision
    _published = test_tft_rotations.TftRotationTests._published
    _seats = test_tft_rotations.TftRotationTests._seats
    _play = test_tft_rotations.TftRotationTests._play
    _generate = test_tft_rotations.TftRotationTests._generate
    _publish_rotation = test_tft_rotations.TftRotationTests._publish_rotation
    _through_rotation = test_tft_rotations.TftRotationTests._through_rotation
    _next = test_tft_rotations.TftRotationTests._next
    _key = staticmethod(test_tft_handoffs.TftHandoffTests._key)
    _record_open = test_tft_handoffs.TftHandoffTests._record_open
    _play_all = test_tft_handoffs.TftHandoffTests._play
    _save_draw = test_tft_handoffs.TftHandoffTests._save_draw
    _publish = test_tft_handoffs.TftHandoffTests._publish
    _advance = test_tft_handoffs.TftHandoffTests._advance
    _stage_one = test_tft_handoffs.TftHandoffTests._stage_one

    def _game(self, draw, number, lobby=1):
        return LobbyGame.objects.get(
            lobby__rotation__draw=draw,
            lobby__rotation__state=LobbyRotation.State.PUBLISHED,
            lobby__number=lobby,
            number=number,
        )

    def _recorded(self, game):
        """The game's recorded seats, best first."""
        return [p.seat for p in game.placements.order_by("in_game_placement")]

    def _preview(self, game, order):
        return preview_tft_correction(
            actor=self.actor,
            game_id=game.pk,
            expected_revision=self._revision(),
            placements={s.pk: place for place, s in enumerate(order, 1)},
        )

    def _apply(self, preview, reason="Scorer swapped two players."):
        return apply_tft_correction(
            actor=self.actor, token=preview["token"], internal_reason=reason
        )

    def _lobby_entries(self, rotation):
        return [
            sorted(lobby.seats.values_list("entry_id", flat=True))
            for lobby in rotation.lobbies.order_by("number")
        ]

    def test_unchanged_placements_are_refused(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        self._through_rotation(draw, 1, 2)
        game = self._game(draw, 1)
        with self.assertRaisesMessage(ValidationError, "Nothing to correct."):
            self._preview(game, self._recorded(game))

    def test_correct_unplayed_draft_rotation_regenerated(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        self._through_rotation(draw, 1, 2)
        draft = self._generate(draw)
        game = self._game(draw, 1)
        preview = self._preview(game, self._recorded(game)[::-1])
        impact = preview["impact"]
        self.assertEqual(impact["superseded_rotations"], [draft.pk])
        self.assertEqual(impact["published_rotations_to_republish"], [])
        self.assertTrue(impact["standings_changed"])
        self.assertIsNone(impact["handoff"])
        self.assertEqual(
            review_tft_correction(actor=self.actor, token=preview["token"]), preview
        )
        self._apply(preview)
        draft.refresh_from_db()
        self.assertEqual(draft.state, LobbyRotation.State.SUPERSEDED)
        rebuilt = draw.rotations.exclude(state=LobbyRotation.State.SUPERSEDED).get(
            number=2
        )
        self.assertEqual((rebuilt.state, rebuilt.version), ("DRAFT", 2))
        standings = tft_standings(draw)
        self.assertEqual(rebuilt.source_fingerprint, standings_fingerprint(standings))
        self.assertEqual(
            [s.entry_id for s in rebuilt.seats.order_by("seed")],
            [s.entry_id for s in standings],
        )
        published = self._publish_rotation(rebuilt)
        self.assertEqual(published.state, LobbyRotation.State.PUBLISHED)

    def test_correct_published_unplayed_rotation_needs_confirmation(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        second = self._next(draw, 1, 2)
        game = self._game(draw, 2, lobby=2)
        preview = self._preview(game, self._recorded(game)[::-1])
        impact = preview["impact"]
        self.assertEqual(impact["superseded_rotations"], [second.pk])
        self.assertEqual(impact["published_rotations_to_republish"], [second.pk])
        self._apply(preview)
        second.refresh_from_db()
        self.assertEqual(second.state, LobbyRotation.State.SUPERSEDED)
        rebuilt = draw.rotations.exclude(state=LobbyRotation.State.SUPERSEDED).get(
            number=2
        )
        self.assertEqual(rebuilt.state, LobbyRotation.State.PUBLISHED)
        self.assertIsNotNone(rebuilt.published_at)
        self.assertEqual((rebuilt.first_game, rebuilt.last_game), (3, 4))
        self.assertEqual(
            [s.entry_id for s in rebuilt.seats.order_by("seed")],
            [s.entry_id for s in tft_standings(draw)],
        )
        # The republished rotation is playable.
        self._play(draw, 3)

    def test_played_rotation_never_reshuffled(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        second = self._next(draw, 1, 2)
        played = self._game(draw, 3)
        record_tft_game(
            actor=self.actor,
            game_id=played.pk,
            expected_revision=self._revision(),
            placements={s.pk: i for i, s in enumerate(self._seats(played), 1)},
        )
        lobbies = self._lobby_entries(second)
        before = tft_standings(draw)
        game = self._game(draw, 1)
        preview = self._preview(game, self._recorded(game)[::-1])
        self.assertEqual(preview["impact"]["superseded_rotations"], [])
        self.assertEqual(preview["impact"]["published_rotations_to_republish"], [])
        self._apply(preview)
        second.refresh_from_db()
        self.assertEqual(second.state, LobbyRotation.State.PUBLISHED)
        self.assertEqual(self._lobby_entries(second), lobbies)
        self.assertNotEqual(tft_standings(draw), before)

    def test_changeset_has_before_after_and_reason(self):
        draw = self._published(14, game_count=2)
        self._play(draw, 1)
        game = self._game(draw, 1)
        recorded = self._recorded(game)
        preview = self._preview(game, recorded[::-1])
        for reason in ("", "   "):
            with self.subTest(reason=reason), self.assertRaises(ValidationError):
                self._apply(preview, reason)
        self._apply(preview, "Lobby host misreported.")
        change = ChangeSet.objects.get(kind="tft_game_corrected")
        self.assertEqual(change.internal_reason, "Lobby host misreported.")
        size = len(recorded)
        self.assertEqual(
            change.private_data["before"],
            {str(s.pk): place for place, s in enumerate(recorded, 1)},
        )
        self.assertEqual(
            change.private_data["after"],
            {str(s.pk): size + 1 - place for place, s in enumerate(recorded, 1)},
        )
        self.assertEqual(change.private_data["game_id"], game.pk)
        self.assertEqual(change.private_data["impact"], preview["impact"])
        self.assertEqual(
            change.public_data,
            {
                "kind": "tft_game_corrected",
                "stage_id": draw.stage_id,
                "lobby_number": 1,
                "game_number": 1,
            },
        )
        self.assertEqual(
            dict(
                GamePlacement.objects.filter(game=game).values_list(
                    "seat_id", "in_game_placement"
                )
            ),
            {s.pk: size + 1 - place for place, s in enumerate(recorded, 1)},
        )

    def test_rejects_unrecorded_game_and_bad_placements(self):
        draw = self._published(14, game_count=2)
        self._play(draw, 1)
        with self.assertRaises(ValidationError):
            self._preview(self._game(draw, 2), self._seats(self._game(draw, 2)))
        game = self._game(draw, 1)
        recorded = self._recorded(game)
        with self.assertRaises(ValidationError):
            self._preview(game, recorded[:-1])
        with self.assertRaises(ValidationError):
            preview_tft_correction(
                actor=self.actor,
                game_id=game.pk,
                expected_revision=self._revision(),
                placements={**{s.pk: 1 for s in recorded}},
            )

    def test_correction_changes_champion(self):
        draw = self._published(6, game_count=1)
        self._play(draw, 1)
        game = self._game(draw, 1)
        recorded = self._recorded(game)
        stage = draw.stage
        stage.refresh_from_db()
        self.assertEqual(stage.champion_id, recorded[0].entry.entrant_id)
        preview = self._preview(game, [recorded[1], recorded[0], *recorded[2:]])
        impact = preview["impact"]
        self.assertEqual(impact["champion_before"], recorded[0].entry.entrant_id)
        self.assertEqual(impact["champion_after"], recorded[1].entry.entrant_id)
        self._apply(preview)
        stage.refresh_from_db()
        self.assertEqual(stage.champion_id, recorded[1].entry.entrant_id)

    def test_correction_projects_saved_successor_draw(self):
        draw = self._stage_one(
            14, game_count=1, advancement_mode="OVERALL", advancement_count=8
        )
        self._play_all(draw, defaultdict(int))
        successor_stage = self.competition.stages.get(sequence=2)
        successor = generate_next_stage_draw(
            actor=self.actor,
            stage_id=successor_stage.pk,
            expected_revision=self._revision(),
        )
        game = self._game(draw, 1)
        order = self._recorded(game)[::-1]
        before = set(tft_qualification(draw)["qualifier_entry_ids"])
        preview = self._preview(game, order)
        impact = preview["impact"]
        self.assertTrue(impact["qualification_changed"])
        self.assertEqual(impact["handoff"]["superseded_draw_ids"], [successor.pk])
        self._apply(preview)
        self.assertNotEqual(set(tft_qualification(draw)["qualifier_entry_ids"]), before)
        successor.refresh_from_db()
        self.assertEqual(successor.state, StageDraw.State.SUPERSEDED)

    def test_order_change_retires_unplayed_tft_successor(self):
        draw = self._stage_one(
            14, game_count=1, advancement_mode="OVERALL", advancement_count=8
        )
        self._play_all(draw, defaultdict(int))
        successor = self._advance(2)
        game = self._game(draw, 1)
        winner, runner_up, *rest = self._recorded(game)
        before = tft_qualification(draw)["qualifier_entry_ids"]
        preview = self._preview(game, [runner_up, winner, *rest])
        self.assertEqual(
            preview["impact"]["handoff"]["superseded_draw_ids"], [successor.pk]
        )
        self.assertEqual(preview["impact"]["handoff"]["reset_games"], [])
        self._apply(preview)
        after = tft_qualification(draw)["qualifier_entry_ids"]
        self.assertEqual(set(after), set(before))
        self.assertNotEqual(after, before)
        successor.refresh_from_db()
        self.assertEqual(successor.state, StageDraw.State.SUPERSEDED)
        regenerated = generate_next_stage_draw(
            actor=self.actor,
            stage_id=successor.stage_id,
            expected_revision=self._revision(),
        )
        self.assertEqual(
            [e.source_entry_id for e in regenerated.entries.order_by("seed")], after
        )

    def test_retired_tft_successor_discloses_recorded_games(self):
        draw = self._stage_one(
            14,
            game_count=1,
            final_games=2,
            advancement_mode="OVERALL",
            advancement_count=8,
        )
        self._play_all(draw, defaultdict(int))
        successor = self._advance(2)
        played = self._game(successor, 1)
        record_tft_game(
            actor=self.actor,
            game_id=played.pk,
            expected_revision=self._revision(),
            placements={s.pk: i for i, s in enumerate(self._seats(played), 1)},
        )
        game = self._game(draw, 1)
        preview = self._preview(game, self._recorded(game)[::-1])
        handoff = preview["impact"]["handoff"]
        self.assertEqual(handoff["superseded_draw_ids"], [successor.pk])
        self.assertEqual(
            handoff["reset_games"],
            [
                {
                    "stage_id": successor.stage_id,
                    "draw_id": successor.pk,
                    "lobby_number": 1,
                    "game_number": 1,
                    "was_published": True,
                }
            ],
        )
        from competitions.handoff_commands import public_handoff_impact

        self.assertEqual(
            public_handoff_impact(handoff)["reset_games"],
            [
                {
                    "stage_id": successor.stage_id,
                    "draw_id": successor.pk,
                    "lobby_number": 1,
                    "game_number": 1,
                }
            ],
        )

    def test_correction_ripples_through_carried_chain(self):
        self._competition(24)
        self._tft(game_count=1, advancement_mode="OVERALL", advancement_count=16)
        self._tft(2, game_count=3, reseed_interval=1, carry_points=True)
        self._save_draw()
        first = self._publish(1)
        self._play_all(first, defaultdict(int))
        second = self._advance(2)
        tally = defaultdict(int)
        self._record_open(second, tally, 2)
        played = publish_tft_rotation(
            actor=self.actor,
            rotation_id=generate_tft_rotation(
                actor=self.actor,
                stage_id=second.stage_id,
                expected_revision=self._revision(),
            ).pk,
            expected_revision=self._revision(),
        )
        self._record_open(second, tally, 2)
        draft = self._generate(second)
        played_lobbies = self._lobby_entries(played)
        before = tft_standings(second)
        qualifiers = set(tft_qualification(first)["qualifier_entry_ids"])

        game = self._game(first, 1)
        winner, runner_up, *rest = self._recorded(game)
        preview = self._preview(game, [runner_up, winner, *rest])
        impact = preview["impact"]
        changed_stages = {row["stage_id"] for row in impact["standings_changed"]}
        self.assertEqual(changed_stages, {first.stage_id, second.stage_id})
        self.assertEqual(impact["superseded_rotations"], [draft.pk])
        self.assertEqual(impact["published_rotations_to_republish"], [])
        self.assertEqual(impact["handoff"]["retained_draw_ids"], [second.pk])

        self._apply(preview)
        self.assertEqual(
            set(tft_qualification(first)["qualifier_entry_ids"]), qualifiers
        )
        after = tft_standings(second)
        self.assertNotEqual(after, before)
        by_entrant = {
            e.pk: e.source_entry.entrant_id
            for e in second.entries.select_related("source_entry")
        }
        points = {by_entrant[s.entry_id]: s.carried_points for s in after}
        old = {by_entrant[s.entry_id]: s.carried_points for s in before}
        self.assertEqual(
            points[winner.entry.entrant_id] - old[winner.entry.entrant_id],
            -(points[runner_up.entry.entrant_id] - old[runner_up.entry.entrant_id]),
        )
        self.assertLess(points[winner.entry.entrant_id], old[winner.entry.entrant_id])
        played.refresh_from_db()
        self.assertEqual(played.state, LobbyRotation.State.PUBLISHED)
        self.assertEqual(self._lobby_entries(played), played_lobbies)
        draft.refresh_from_db()
        self.assertEqual(draft.state, LobbyRotation.State.SUPERSEDED)
        rebuilt = second.rotations.exclude(state=LobbyRotation.State.SUPERSEDED).get(
            number=3
        )
        self.assertEqual(rebuilt.state, LobbyRotation.State.DRAFT)
        self.assertEqual(rebuilt.source_fingerprint, standings_fingerprint(after))
        second.refresh_from_db()
        self.assertEqual(second.state, StageDraw.State.PUBLISHED)

    def test_stale_token_rejected_after_other_change(self):
        draw = self._published(14, game_count=2)
        self._play(draw, 1)
        game = self._game(draw, 1)
        preview = self._preview(game, self._recorded(game)[::-1])
        self._play(draw, 2)
        with self.assertRaises(ValidationError):
            review_tft_correction(actor=self.actor, token=preview["token"])
        with self.assertRaises(ValidationError):
            self._apply(preview)
        with self.assertRaises(ValidationError):
            apply_tft_correction(
                actor=self.actor, token="tampered", internal_reason="x"
            )
        self.assertFalse(ChangeSet.objects.filter(kind="tft_game_corrected").exists())
