from django.core.exceptions import ValidationError
from django.test import TestCase

from competitions import lifecycle_commands as lifecycle
from competitions.models import (
    ChangeSet,
    CompetitionEntrant,
    GamePlacement,
    LobbyGame,
    LobbyRotation,
    LobbySeat,
    Stage,
)
from competitions.tests import test_tft_games, test_tft_rotations
from competitions.tft_commands import (
    apply_tft_move,
    preview_tft_move,
    tft_standings,
)


class TftLifecycleTests(TestCase):
    setUp = test_tft_games.TftGameTests.setUp
    _registration = test_tft_games.TftGameTests._registration
    _competition = test_tft_games.TftGameTests._competition
    _tft = test_tft_games.TftGameTests._tft
    _revision = test_tft_games.TftGameTests._revision
    _published = test_tft_games.TftGameTests._published
    _game = test_tft_games.TftGameTests._game
    _seats = test_tft_games.TftGameTests._seats
    _record = test_tft_games.TftGameTests._record
    _play = test_tft_games.TftGameTests._play
    _generate = test_tft_rotations.TftRotationTests._generate
    _publish_rotation = test_tft_rotations.TftRotationTests._publish_rotation

    def _transition(self, entrant, status="WITHDRAWN"):
        preview = lifecycle.preview_entrant_transition(
            actor=self.actor,
            entrant_id=entrant.pk,
            expected_revision=self._revision(),
            status=status,
        )
        lifecycle.apply_entrant_transition(
            actor=self.actor, token=preview["token"], internal_reason="No show"
        )
        return preview

    def _withdraw_from(self, draw, lobby, count=1):
        """Withdraw the last `count` active seats of a lobby of the first rotation."""
        game = LobbyGame.objects.filter(
            lobby__rotation__draw=draw, lobby__number=lobby
        ).first()
        previews = []
        for seat in self._seats(game)[::-1][:count]:
            previews.append(self._transition(seat.entry.entrant))
        return previews

    def _move_args(self, draw, lobby=2):
        return {
            "actor": self.actor,
            "lobby_id": LobbyGame.objects.filter(
                lobby__rotation__draw=draw, lobby__number=lobby
            )
            .first()
            .lobby_id,
            "expected_revision": self._revision(),
        }

    def test_withdraw_after_publish_vacates_seat_only(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        rotation = draw.rotations.get()
        fingerprint = rotation.source_fingerprint
        game = self._game(draw, 1)
        seats = self._seats(game)
        before_other = list(
            LobbySeat.objects.filter(lobby__number=2).values_list("pk", "vacated_at")
        )
        (preview,) = self._withdraw_from(draw, 1)
        self.assertEqual(
            preview["tft_seat_impacts"],
            [
                {
                    "stage_id": draw.stage_id,
                    "rotation_number": 1,
                    "lobby_number": 1,
                }
            ],
        )
        self.assertEqual(preview["match_impacts"], [])
        self.assertEqual(
            list(
                LobbySeat.objects.filter(lobby__number=2).values_list(
                    "pk", "vacated_at"
                )
            ),
            before_other,
        )
        vacated = LobbySeat.objects.get(pk=seats[-1].pk)
        self.assertIsNotNone(vacated.vacated_at)
        self.assertEqual(
            LobbySeat.objects.filter(
                lobby=game.lobby, vacated_at__isnull=False
            ).count(),
            1,
        )
        rotation.refresh_from_db()
        self.assertEqual(rotation.source_fingerprint, fingerprint)
        active = self._seats(game)
        self.assertEqual(len(active), 7)
        self._record(game)
        self.assertEqual(
            sorted(
                GamePlacement.objects.filter(game=game).values_list(
                    "in_game_placement", flat=True
                )
            ),
            list(range(1, 8)),
        )
        standing = {s.entry_id: s for s in tft_standings(draw)}[active[0].entry_id]
        self.assertEqual(standing.placements[0], 2)
        self.assertEqual(standing.points, 7)

    def test_two_withdrawals_record_six_seat_game_as_three_to_eight(self):
        draw = self._published(16, game_count=2)
        self._withdraw_from(draw, 1, count=2)
        game = self._game(draw, 1)
        active = self._seats(game)
        self.assertEqual(len(active), 6)
        self._record(game)
        standings = {s.entry_id: s for s in tft_standings(draw)}
        self.assertEqual(
            [standings[s.entry_id].placements[0] for s in active], [3, 4, 5, 6, 7, 8]
        )
        self.assertEqual(
            [standings[s.entry_id].points for s in active], [6, 5, 4, 3, 2, 1]
        )

    def test_recorded_placements_survive_withdrawal(self):
        draw = self._published(16, game_count=2, reseed_interval=1)
        self._play(draw, 1)
        placements = GamePlacement.objects.count()
        game = self._game(draw, 1)
        entrant = self._seats(game)[0].entry.entrant
        rotation_two = self._generate(draw)
        self.assertTrue(rotation_two.seats.filter(entry__entrant=entrant).exists())
        points = {s.entry_id: s.points for s in tft_standings(draw)}
        preview = self._transition(entrant)
        self.assertEqual(GamePlacement.objects.count(), placements)
        self.assertEqual({s.entry_id: s.points for s in tft_standings(draw)}, points)
        # Rotation 1's lobby is fully played, so its seat stays; the draft is superseded.
        self.assertEqual(preview["tft_seat_impacts"], [])
        self.assertEqual(
            preview["tft_superseded_rotations"],
            [{"stage_id": draw.stage_id, "rotation_number": 2}],
        )
        self.assertFalse(
            LobbySeat.objects.filter(
                rotation__number=1, entry__entrant=entrant, vacated_at__isnull=False
            ).exists()
        )
        rotation_two.refresh_from_db()
        self.assertEqual(rotation_two.state, LobbyRotation.State.SUPERSEDED)
        self.assertFalse(
            LobbySeat.objects.filter(rotation=rotation_two, vacated_at__isnull=False)
        )

    def test_restore_does_not_reseat_published_rotation(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        entrant = self._seats(self._game(draw, 1))[-1].entry.entrant
        self._transition(entrant)
        self._transition(entrant, "ACTIVE")
        entrant.refresh_from_db()
        self.assertEqual(entrant.status, CompetitionEntrant.Status.ACTIVE)
        self.assertFalse(
            LobbySeat.objects.filter(
                entry__entrant=entrant, vacated_at__isnull=True
            ).exists()
        )
        self._play(draw, 1)
        self._play(draw, 2)
        rotation = self._generate(draw)
        self.assertTrue(rotation.seats.filter(entry__entrant=entrant).exists())
        self._publish_rotation(rotation)

    def test_withdrawal_completes_stage_when_remaining_games_recorded(self):
        draw = self._published(6, game_count=1)
        self._play(draw, 1)
        stage = draw.stage
        stage.refresh_from_db()
        self.assertEqual(stage.status, Stage.Status.COMPLETE)
        entrant = self._seats(self._game(draw, 1))[0].entry.entrant
        self._transition(entrant)
        stage.refresh_from_db()
        self.assertEqual(stage.status, Stage.Status.COMPLETE)
        self.assertNotEqual(stage.champion_id, entrant.pk)

    def _offered(self, draw):
        return preview_tft_move(**self._move_args(draw))

    def test_move_offered_only_when_largest_has_7(self):
        # 12 entrants seat 6 and 6: dropping one leaves 5 and 6, no spare player.
        draw = self._published(12, game_count=2)
        self._withdraw_from(draw, 1)
        self.assertIsNone(preview_tft_move(**self._move_args(draw, lobby=1)))
        self.assertIsNone(preview_tft_move(**self._move_args(draw, lobby=2)))

    def test_move_offered_from_seven_to_five(self):
        draw = self._published(13, game_count=2)
        self.assertEqual(
            [len(self._seats(self._game(draw, 1, lobby=n))) for n in (1, 2)], [7, 6]
        )
        self.assertIsNone(self._offered(draw))
        self._withdraw_from(draw, 2)
        mover = self._seats(self._game(draw, 1))[-1]
        self.assertEqual(
            self._offered(draw),
            {
                "entrant_id": mover.entry.entrant_id,
                "from_lobby": 1,
                "to_lobby": 2,
                "seed": mover.seed,
            },
        )
        # Only the short lobby is offered the move.
        self.assertIsNone(preview_tft_move(**self._move_args(draw, lobby=1)))

    def test_move_applies_once_and_records_changeset(self):
        draw = self._published(13, game_count=2)
        rotation = draw.rotations.get()
        fingerprint = rotation.source_fingerprint
        self._withdraw_from(draw, 2)
        offered = self._offered(draw)
        old = self._seats(self._game(draw, 1))[-1]
        seat = apply_tft_move(**self._move_args(draw), internal_reason="Fill lobby")
        old.refresh_from_db()
        self.assertIsNotNone(old.vacated_at)
        self.assertEqual(seat.moved_from_id, old.pk)
        self.assertEqual(
            (seat.entry_id, seat.seed, seat.rotation_id, seat.lobby.number),
            (old.entry_id, old.seed, old.rotation_id, offered["to_lobby"]),
        )
        self.assertIsNone(seat.vacated_at)
        self.assertEqual(
            [len(self._seats(self._game(draw, 1, lobby=n))) for n in (1, 2)], [6, 6]
        )
        change = ChangeSet.objects.get(kind="tft_seat_moved")
        self.assertEqual(
            change.private_data,
            {
                "entrant_id": offered["entrant_id"],
                "from_lobby": 1,
                "to_lobby": 2,
                "seed": offered["seed"],
            },
        )
        self.assertEqual(change.internal_reason, "Fill lobby")
        self.assertEqual(
            change.public_data,
            {
                "kind": "tft_seat_moved",
                "stage_id": draw.stage_id,
                "from_lobby": 1,
                "to_lobby": 2,
            },
        )
        rotation.refresh_from_db()
        self.assertEqual(rotation.source_fingerprint, fingerprint)
        self.assertIsNone(self._offered(draw))
        with self.assertRaises(ValidationError):
            apply_tft_move(**self._move_args(draw))
        self.assertEqual(ChangeSet.objects.filter(kind="tft_seat_moved").count(), 1)
        for lobby in (1, 2):
            self._record(self._game(draw, 1, lobby=lobby))

    def test_declined_move_plays_short(self):
        draw = self._published(13, game_count=2)
        self._withdraw_from(draw, 2)
        self.assertIsNotNone(self._offered(draw))
        game = self._game(draw, 1, lobby=2)
        self.assertEqual(len(self._seats(game)), 5)
        self._record(game)
        self.assertEqual(
            sorted(
                GamePlacement.objects.filter(game=game).values_list(
                    "in_game_placement", flat=True
                )
            ),
            [1, 2, 3, 4, 5],
        )
        standings = {s.entry_id: s for s in tft_standings(draw)}
        self.assertEqual(standings[self._seats(game)[0].entry_id].placements[0], 4)
        self.assertFalse(ChangeSet.objects.filter(kind="tft_seat_moved").exists())

    def test_move_refused_after_short_lobby_next_game_started(self):
        draw = self._published(13, game_count=2)
        self._withdraw_from(draw, 2)
        self.assertIsNotNone(self._offered(draw))
        self._record(self._game(draw, 1, lobby=2))
        self.assertIsNone(self._offered(draw))
        with self.assertRaises(ValidationError):
            apply_tft_move(**self._move_args(draw))
        self.assertFalse(ChangeSet.objects.filter(kind="tft_seat_moved").exists())
        self.assertEqual(len(self._seats(self._game(draw, 1, lobby=1))), 7)

    def test_move_refused_on_stale_revision(self):
        draw = self._published(13, game_count=2)
        self._withdraw_from(draw, 2)
        args = self._move_args(draw)
        self._record(self._game(draw, 1, lobby=1))
        with self.assertRaises(ValidationError):
            apply_tft_move(**args)
