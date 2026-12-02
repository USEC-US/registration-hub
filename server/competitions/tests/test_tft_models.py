from datetime import timedelta

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from competitions.models import (
    Competition,
    CompetitionEntrant,
    GamePlacement,
    Lobby,
    LobbyGame,
    LobbyRotation,
    LobbySeat,
    Stage,
    StageDraw,
    StageEntry,
)
from registrations.models import Registration
from tournaments.models import Game, Tournament, TournamentGame

POINTS = [8, 7, 6, 5, 4, 3, 2, 1]


class TftModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        game = Game.objects.create(name="TFT", slug="tft")
        tournament = Tournament.objects.create(name="Cup", slug="cup")
        division = TournamentGame.objects.create(
            tournament=tournament,
            game=game,
            main_roster_size=1,
            substitute_limit=0,
            registration_opens_at=timezone.now() - timedelta(days=1),
            registration_closes_at=timezone.now() + timedelta(days=1),
            fee_amount="0.00",
            fee_currency="VND",
        )
        cls.competition = Competition.objects.create(tournament_game=division)

    def stage(self, sequence=1, **overrides):
        fields = {
            "competition": self.competition,
            "sequence": sequence,
            "name": f"Stage {sequence}",
            "format": Stage.Format.TFT,
            "series_mode": Stage.SeriesMode.BEST_OF,
            "default_series_length": 1,
            "tft_game_count": 5,
            "tft_placement_method": Stage.TftPlacementMethod.SNAKE,
            "tft_points": POINTS,
            "tft_tiebreak_preset": Stage.TftTiebreakPreset.SIMPLE,
        }
        fields.update(overrides)
        return Stage.objects.create(**fields)

    def assertRejected(self, sequence=1, **overrides):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.stage(sequence, **overrides)

    def test_valid_tft_stage(self):
        stage = self.stage(
            tft_reseed_interval=2,
            tft_advancement_mode=Stage.TftAdvancementMode.OVERALL,
            advancement_count=1024,
        )
        self.assertEqual(Stage.objects.get(pk=stage.pk).tft_points, POINTS)

    def test_tft_fields_rejected_on_other_formats(self):
        self.assertRejected(
            format=Stage.Format.SWISS_FIXED,
            swiss_round_count=3,
            advancement_count=2,
            tft_game_count=3,
            tft_placement_method="",
            tft_points=None,
            tft_tiebreak_preset="",
        )
        self.assertRejected(
            format=Stage.Format.SINGLE_ELIMINATION,
            tft_game_count=None,
            tft_placement_method="",
            tft_points=None,
            tft_tiebreak_preset="",
            tft_carry_points=True,
            sequence=2,
        )

    def test_tft_requires_its_own_fields(self):
        self.assertRejected(tft_game_count=None)
        self.assertRejected(tft_points=None)
        self.assertRejected(tft_placement_method="")
        self.assertRejected(tft_tiebreak_preset="")
        self.assertRejected(tft_tiebreak_preset="OTHER")

    def test_tft_game_count_range(self):
        for count in (0, 21):
            with self.subTest(count=count):
                self.assertRejected(tft_game_count=count)
        self.stage(1, tft_game_count=1)
        self.stage(2, tft_game_count=20)

    def test_reseed_interval_below_game_count(self):
        self.assertRejected(tft_reseed_interval=0)
        self.assertRejected(tft_reseed_interval=5)
        self.stage(tft_reseed_interval=4)

    def test_per_lobby_requires_no_reseed(self):
        mode = Stage.TftAdvancementMode.PER_LOBBY
        self.assertRejected(
            tft_advancement_mode=mode, advancement_count=2, tft_reseed_interval=2
        )
        self.stage(tft_advancement_mode=mode, advancement_count=2)

    def test_per_lobby_count_1_to_5(self):
        mode = Stage.TftAdvancementMode.PER_LOBBY
        for count in (0, 6, None):
            with self.subTest(count=count):
                self.assertRejected(tft_advancement_mode=mode, advancement_count=count)
        self.stage(1, tft_advancement_mode=mode, advancement_count=1)
        self.stage(2, tft_advancement_mode=mode, advancement_count=5)

    def test_overall_advancement_range(self):
        self.assertRejected(advancement_count=1025)
        self.assertRejected(advancement_count=0)

    def test_carry_points_needs_a_previous_stage(self):
        self.assertRejected(tft_carry_points=True)
        self.stage(2, tft_carry_points=True)


class TftLobbyModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        game = Game.objects.create(name="TFT", slug="tft")
        tournament = Tournament.objects.create(name="Cup", slug="cup")
        division = TournamentGame.objects.create(
            tournament=tournament,
            game=game,
            main_roster_size=1,
            substitute_limit=0,
            registration_opens_at=timezone.now() - timedelta(days=1),
            registration_closes_at=timezone.now() + timedelta(days=1),
            fee_amount="0.00",
            fee_currency="VND",
        )
        competition = Competition.objects.create(tournament_game=division)
        stage = Stage.objects.create(
            competition=competition,
            sequence=1,
            name="Stage",
            format=Stage.Format.TFT,
            series_mode=Stage.SeriesMode.BEST_OF,
            default_series_length=1,
            tft_game_count=3,
            tft_placement_method="SNAKE",
            tft_points=POINTS,
            tft_tiebreak_preset="SIMPLE",
        )
        cls.draw = StageDraw.objects.create(stage=stage, version=1)
        cls.entries = []
        for number in range(1, 4):
            registration = Registration.objects.create(
                tournament_game=division,
                status="APPROVED",
                fee_amount_snapshot=0,
                fee_currency_snapshot="VND",
            )
            entrant = CompetitionEntrant.objects.create(
                competition=competition,
                registration=registration,
                display_name=f"Player {number}",
            )
            cls.entries.append(
                StageEntry.objects.create(draw=cls.draw, entrant=entrant, seed=number)
            )

    def rotation(self, number=1, **overrides):
        fields = {
            "draw": self.draw,
            "number": number,
            "first_game": 1,
            "last_game": 3,
            "version": 1,
            "placement_method": "SNAKE",
        }
        fields.update(overrides)
        return LobbyRotation.objects.create(**fields)

    def seat(self, lobby, entry, seed, **overrides):
        return LobbySeat.objects.create(
            lobby=lobby, rotation=lobby.rotation, entry=entry, seed=seed, **overrides
        )

    def test_one_current_rotation_per_number(self):
        first = self.rotation(state="PUBLISHED")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.rotation(version=2, state="DRAFT")
        first.state = LobbyRotation.State.SUPERSEDED
        first.save()
        self.rotation(version=2, state="DRAFT")
        self.rotation(2)

    def test_lobby_size_range(self):
        rotation = self.rotation()
        for size in (5, 9):
            with self.assertRaises(IntegrityError), transaction.atomic():
                Lobby.objects.create(
                    rotation=rotation, number=1, size_at_generation=size
                )
        Lobby.objects.create(rotation=rotation, number=1, size_at_generation=6)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Lobby.objects.create(rotation=rotation, number=1, size_at_generation=8)

    def test_unique_active_seat_per_rotation_entry(self):
        lobby = Lobby.objects.create(
            rotation=self.rotation(), number=1, size_at_generation=8
        )
        entry = self.entries[0]
        old = self.seat(lobby, entry, 1, vacated_at=timezone.now())
        self.seat(lobby, entry, 2)
        self.assertIsNotNone(old.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.seat(lobby, entry, 3)

    def test_unique_rotation_seed(self):
        rotation = self.rotation()
        first = Lobby.objects.create(rotation=rotation, number=1, size_at_generation=6)
        second = Lobby.objects.create(rotation=rotation, number=2, size_at_generation=6)
        self.seat(first, self.entries[0], 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.seat(second, self.entries[1], 1)
        self.seat(second, self.entries[1], 1, vacated_at=timezone.now())
        self.seat(second, self.entries[1], 2)

    def test_unique_game_placement(self):
        lobby = Lobby.objects.create(
            rotation=self.rotation(), number=1, size_at_generation=6
        )
        seats = [self.seat(lobby, e, e.seed) for e in self.entries[:2]]
        game = LobbyGame.objects.create(lobby=lobby, number=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            LobbyGame.objects.create(lobby=lobby, number=1)
        GamePlacement.objects.create(game=game, seat=seats[0], in_game_placement=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            GamePlacement.objects.create(game=game, seat=seats[0], in_game_placement=2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            GamePlacement.objects.create(game=game, seat=seats[1], in_game_placement=1)
        for place in (0, 9):
            with self.assertRaises(IntegrityError), transaction.atomic():
                GamePlacement.objects.create(
                    game=game, seat=seats[1], in_game_placement=place
                )
        GamePlacement.objects.create(game=game, seat=seats[1], in_game_placement=8)
