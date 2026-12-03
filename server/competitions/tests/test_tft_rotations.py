from django.core.exceptions import ValidationError
from django.test import TestCase

from competitions.models import (
    ChangeSet,
    CompetitionEntrant,
    GamePlacement,
    LobbyGame,
    LobbyRotation,
    Stage,
)
from competitions.tests import test_tft_games
from competitions.tft_commands import (
    generate_tft_rotation,
    publish_tft_rotation,
    record_tft_game,
    tft_standings,
)


class TftRotationTests(TestCase):
    setUp = test_tft_games.TftGameTests.setUp
    _registration = test_tft_games.TftGameTests._registration
    _competition = test_tft_games.TftGameTests._competition
    _tft = test_tft_games.TftGameTests._tft
    _revision = test_tft_games.TftGameTests._revision
    _published = test_tft_games.TftGameTests._published
    _seats = test_tft_games.TftGameTests._seats

    def _play(self, draw, number):
        """Record one game number across every lobby of the published rotation."""
        for game in LobbyGame.objects.filter(
            lobby__rotation__draw=draw,
            lobby__rotation__state=LobbyRotation.State.PUBLISHED,
            number=number,
        ):
            record_tft_game(
                actor=self.actor,
                game_id=game.pk,
                expected_revision=self._revision(),
                placements={s.pk: i for i, s in enumerate(self._seats(game), 1)},
            )

    def _generate(self, draw):
        return generate_tft_rotation(
            actor=self.actor,
            stage_id=draw.stage_id,
            expected_revision=self._revision(),
        )

    def _publish_rotation(self, rotation):
        return publish_tft_rotation(
            actor=self.actor,
            rotation_id=rotation.pk,
            expected_revision=self._revision(),
        )

    def _through_rotation(self, draw, first, last):
        for number in range(first, last + 1):
            self._play(draw, number)

    def _next(self, draw, first, last):
        """Play games first..last, then generate and publish the next rotation."""
        self._through_rotation(draw, first, last)
        rotation = self._generate(draw)
        return self._publish_rotation(rotation)

    def test_cannot_generate_before_rotation_complete(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        with self.assertRaises(ValidationError):
            self._generate(draw)
        self._play(draw, 1)
        with self.assertRaises(ValidationError):
            self._generate(draw)
        self.assertEqual(draw.rotations.count(), 1)

    def test_reseed_uses_current_standings_snake(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        self._through_rotation(draw, 1, 2)
        order = [s.entry_id for s in tft_standings(draw)]
        rotation = self._generate(draw)
        self.assertEqual(
            (rotation.number, rotation.first_game, rotation.last_game), (2, 3, 4)
        )
        self.assertEqual(rotation.state, LobbyRotation.State.DRAFT)
        lobby = rotation.lobbies.get(number=1)
        seats = lobby.seats.order_by("seed")
        self.assertEqual(
            [s.entry_id for s in seats],
            [order[i - 1] for i in (1, 4, 5, 8, 9, 12, 13, 16)],
        )
        self.assertEqual([s.seed for s in seats], [1, 4, 5, 8, 9, 12, 13, 16])
        self.assertEqual(lobby.games.count(), 2)

    def test_reseed_excludes_withdrawn_and_resizes(self):
        draw = self._published(18, game_count=2, reseed_interval=1)
        self._play(draw, 1)
        for entry in draw.entries.order_by("-seed")[:2]:
            entry.entrant.status = CompetitionEntrant.Status.WITHDRAWN
            entry.entrant.save()
        rotation = self._generate(draw)
        self.assertEqual(
            list(rotation.lobbies.values_list("size_at_generation", flat=True)),
            [8, 8],
        )
        self.assertEqual(rotation.seats.count(), 16)

    def test_reseed_blocked_field(self):
        draw = self._published(16, game_count=2, reseed_interval=1)
        self._play(draw, 1)
        for entry in draw.entries.order_by("-seed")[:6]:
            entry.entrant.status = CompetitionEntrant.Status.WITHDRAWN
            entry.entrant.save()
        with self.assertRaisesMessage(ValidationError, "at least 6"):
            self._generate(draw)
        self.assertEqual(draw.rotations.count(), 1)

    def test_last_rotation_shorter(self):
        draw = self._published(6, game_count=5, reseed_interval=2)
        second = self._next(draw, 1, 2)
        third = self._next(draw, 3, 4)
        self.assertEqual(
            [(r.first_game, r.last_game) for r in (second, third)], [(3, 4), (5, 5)]
        )
        self._play(draw, 5)
        with self.assertRaises(ValidationError):
            self._generate(draw)

    def test_no_reseed_when_interval_null(self):
        draw = self._published(6, game_count=2)
        self._through_rotation(draw, 1, 2)
        with self.assertRaises(ValidationError):
            self._generate(draw)

    def test_regenerate_supersedes_draft(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        self._through_rotation(draw, 1, 2)
        first = self._generate(draw)
        second = self._generate(draw)
        first.refresh_from_db()
        self.assertEqual(first.state, LobbyRotation.State.SUPERSEDED)
        self.assertEqual((second.state, second.version), ("DRAFT", 2))
        self.assertTrue(
            ChangeSet.objects.filter(kind="tft_rotation_saved")
            .order_by("-pk")
            .first()
            .private_data["regenerated"]
        )

    def test_publish_rotation_requires_draft_and_fingerprint_match(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        self._through_rotation(draw, 1, 2)
        rotation = self._generate(draw)
        rows = list(
            GamePlacement.objects.filter(
                game__lobby__rotation__draw=draw, game__lobby__number=1, game__number=1
            ).order_by("in_game_placement")[:2]
        )

        def swap():
            """Exchange the two best placements, via delete since the range is tight."""
            pairs = [(r.game_id, r.seat_id, r.in_game_placement) for r in rows]
            GamePlacement.objects.filter(pk__in=[r.pk for r in rows]).delete()
            rows[:] = [
                GamePlacement.objects.create(
                    game_id=g, seat_id=seat, in_game_placement=pairs[1 - i][2]
                )
                for i, (g, seat, _) in enumerate(pairs)
            ]

        swap()
        with self.assertRaisesMessage(ValidationError, "regenerate"):
            self._publish_rotation(rotation)
        rotation.refresh_from_db()
        self.assertEqual(rotation.state, LobbyRotation.State.DRAFT)
        swap()
        published = self._publish_rotation(rotation)
        self.assertEqual(published.state, LobbyRotation.State.PUBLISHED)
        self.assertIsNotNone(published.published_at)
        with self.assertRaises(ValidationError):
            self._publish_rotation(published)
        change = ChangeSet.objects.filter(kind="tft_rotation_published").get()
        self.assertEqual(change.public_data["kind"], "tft_rotation_published")
        self.assertEqual(change.public_data["stage_id"], draw.stage_id)
        self.assertEqual(change.public_data["rotation_id"], rotation.pk)
        self.assertNotIn("regenerated", change.public_data)

    def test_multi_rotation_final_stage_completes_after_last_rotation(self):
        draw = self._published(6, game_count=4, reseed_interval=2)
        stage = draw.stage
        self._through_rotation(draw, 1, 2)
        stage.refresh_from_db()
        self.assertEqual(stage.status, Stage.Status.IN_PROGRESS)
        self.assertIsNone(stage.champion)
        rotation = self._generate(draw)
        self._publish_rotation(rotation)
        stage.refresh_from_db()
        self.assertEqual(stage.status, Stage.Status.IN_PROGRESS)
        self._play(draw, 3)
        stage.refresh_from_db()
        self.assertNotEqual(stage.status, Stage.Status.COMPLETE)
        self._play(draw, 4)
        stage.refresh_from_db()
        self.assertEqual(stage.status, Stage.Status.COMPLETE)
        self.assertEqual(
            stage.champion_id,
            draw.entries.get(pk=tft_standings(draw)[0].entry_id).entrant_id,
        )

    def _ineligible_seated_then_regenerate(self, make_ineligible):
        draw = self._published(16, game_count=4, reseed_interval=2)
        self._through_rotation(draw, 1, 2)
        rotation = self._generate(draw)
        entry = (
            rotation.seats.select_related("entry__entrant__registration").first().entry
        )
        make_ineligible(entry.entrant)
        with self.assertRaisesMessage(ValidationError, "regenerate"):
            self._publish_rotation(rotation)
        rotation.refresh_from_db()
        self.assertEqual(rotation.state, LobbyRotation.State.DRAFT)
        fresh = self._generate(draw)
        self.assertFalse(fresh.seats.filter(entry=entry).exists())
        self._publish_rotation(fresh)

    def test_publish_refuses_withdrawn_seated_entrant(self):
        def withdraw(entrant):
            entrant.status = CompetitionEntrant.Status.WITHDRAWN
            entrant.save()

        self._ineligible_seated_then_regenerate(withdraw)

    def test_publish_refuses_draft_missing_restored_entrant(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        self._through_rotation(draw, 1, 2)
        entrant = draw.entries.first().entrant
        entrant.status = CompetitionEntrant.Status.WITHDRAWN
        entrant.save()
        rotation = self._generate(draw)
        entrant.status = CompetitionEntrant.Status.ACTIVE
        entrant.save()
        with self.assertRaisesMessage(ValidationError, "regenerate"):
            self._publish_rotation(rotation)
        self._publish_rotation(self._generate(draw))

    def test_publish_refuses_unapproved_seated_registration(self):
        def reject(entrant):
            entrant.registration.status = "REJECTED"
            entrant.registration.save()

        self._ineligible_seated_then_regenerate(reject)
