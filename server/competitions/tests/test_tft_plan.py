from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from competitions.models import NON_TFT_STAGE_FIELDS, ChangeSet, Stage
from competitions.stage_commands import (
    _configured_incoming_count,
    validate_stage_field,
    validate_stage_plan,
)
from competitions.tests import test_commands, test_swiss_plan
from competitions.tft_commands import tft_outgoing_count, tft_points_warning


class TftPlanTests(TestCase):
    setUp = test_commands.CompetitionCommandTests.setUp
    _registration = test_commands.CompetitionCommandTests._registration
    _competition = test_swiss_plan.SwissPlanTests._competition
    _elimination = test_swiss_plan.SwissPlanTests._elimination
    _swiss = test_swiss_plan.SwissPlanTests._swiss
    _rr = test_swiss_plan.SwissPlanTests._rr

    def _tft(self, sequence=1, **overrides):
        from competitions.tft_commands import configure_tft

        self.competition.refresh_from_db()
        values = {
            "actor": self.actor,
            "competition_id": self.competition.pk,
            "expected_revision": self.competition.revision,
            "stage_sequence": sequence,
            "name": f"TFT {sequence}",
            "game_count": 6,
            "reseed_interval": None,
        }
        values.update(overrides)
        return configure_tft(**values)

    def test_configure_tft_saves_defaults_and_changeset(self):
        self._competition(2)
        stage = self._tft(reseed_interval=3)
        stage.refresh_from_db()
        self.assertEqual(stage.format, "TFT")
        self.assertEqual(stage.series_mode, "FIXED_GAMES")
        self.assertEqual(stage.default_series_length, 6)
        self.assertEqual(stage.tft_game_count, 6)
        self.assertEqual(stage.tft_reseed_interval, 3)
        self.assertEqual(stage.tft_placement_method, "SNAKE")
        self.assertEqual(stage.tft_points, [8, 7, 6, 5, 4, 3, 2, 1])
        self.assertEqual(stage.tft_advancement_mode, "")
        self.assertEqual(stage.tft_tiebreak_preset, "SIMPLE")
        self.assertFalse(stage.tft_carry_points)
        self.assertEqual(
            ChangeSet.objects.filter(competition=self.competition).latest("pk").kind,
            "stage_configured",
        )

    def test_reconfigure_updates_same_stage(self):
        self._competition(2)
        first = self._tft()
        second = self._tft(game_count=4, placement_method="STACKED")
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(self.competition.stages.count(), 1)
        second.refresh_from_db()
        self.assertEqual(
            (second.tft_game_count, second.tft_placement_method), (4, "STACKED")
        )

    def test_points_table_validation(self):
        self._competition(2)
        for points in (
            [8, 7, 6, 5, 4, 3, 2],
            [8, 7, 6, 5, 4, 3, 2, 1, 0],
            [8, 7, 6, 5, 4, 3, 2, -1],
            [1, 2, 3, 4, 5, 6, 7, 8],
            [8, 7, 6, 5, 4, 3, 2, 1.5],
            [8, 7, 6, 5, 4, 3, 2, True],
            [8, 7, 6, 5, 4, 3, 2, "1"],
        ):
            with self.subTest(points=points), self.assertRaises(ValidationError):
                self._tft(points=points)
        self.assertFalse(self.competition.stages.exists())
        stage = self._tft(points=[8, 8, 4, 4, 0, 0, 0, 0])
        self.assertEqual(stage.tft_points, [8, 8, 4, 4, 0, 0, 0, 0])

    def test_game_reseed_and_enum_validation(self):
        self._competition(2)
        for overrides in (
            {"game_count": 0},
            {"game_count": 21},
            {"game_count": True},
            {"reseed_interval": 0},
            {"reseed_interval": 6},
            {"placement_method": "ZIGZAG"},
            {"tiebreak_preset": "OTHER"},
            {"advancement_mode": "SOME"},
            {"advancement_mode": "", "advancement_count": 4},
            {"advancement_mode": "OVERALL", "advancement_count": None},
            {"advancement_mode": "PER_LOBBY", "advancement_count": 6},
            {
                "advancement_mode": "PER_LOBBY",
                "advancement_count": 2,
                "reseed_interval": 3,
            },
            {"name": " "},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValidationError):
                self._tft(**overrides)
        self.assertFalse(self.competition.stages.exists())

    def test_team_division_rejected(self):
        self._competition(2)
        self.division.main_roster_size = 5
        self.division.save()
        with self.assertRaises(ValidationError):
            self._tft()

    def test_team_division_plan_rejected(self):
        self._competition(16)
        self._tft()
        self.division.main_roster_size = 5
        self.division.save()
        with self.assertRaises(ValidationError):
            validate_stage_plan(self.competition)

    def test_mixing_formats_rejected(self):
        self._competition(16)
        self._tft(advancement_mode="OVERALL", advancement_count=8)
        self._elimination(2)
        with self.assertRaises(ValidationError):
            validate_stage_plan(self.competition)

    def test_field_cap_tft_1024_bracket_256(self):
        self._competition(2)
        tft = self._tft()
        self.assertEqual(validate_stage_field(tft, 1024), (None, 128 * 6))
        with self.assertRaises(ValidationError):
            validate_stage_field(tft, 1025)
        elimination = Stage(
            name="Final",
            format="SINGLE_ELIMINATION",
            series_mode="BEST_OF",
            default_series_length=3,
        )
        validate_stage_field(elimination, 256)
        with self.assertRaises(ValidationError):
            validate_stage_field(elimination, 257)

    def test_blocked_and_small_fields_rejected(self):
        self._competition(2)
        tft = self._tft()
        for n in (10, 9, 11, 17):
            with (
                self.subTest(n=n),
                self.assertRaisesMessage(ValidationError, "lobbies of at least 6"),
            ):
                validate_stage_field(tft, n)
        for n in (2, 5, 0):
            with self.subTest(n=n), self.assertRaises(ValidationError):
                validate_stage_field(tft, n)
        self.assertEqual(validate_stage_field(tft, 6), (None, 6))
        self.assertEqual(validate_stage_field(tft, 12), (None, 12))
        self.assertEqual(validate_stage_field(tft, None), (None, None))

    def test_per_lobby_outgoing_and_pending(self):
        self._competition(2)
        first = self._tft(advancement_mode="PER_LOBBY", advancement_count=4)
        self.assertEqual(validate_stage_field(first, 128), (64, 16 * 6))
        self.assertEqual(validate_stage_field(first, None), (None, None))
        self.assertEqual(tft_outgoing_count(first, 128), 64)
        self.assertEqual(tft_outgoing_count(first, 12), 8)
        self.assertIsNone(tft_outgoing_count(first, None))
        overall = self._tft(
            advancement_mode="OVERALL", advancement_count=10, game_count=6
        )
        self.assertEqual(tft_outgoing_count(overall, None), 10)

    def test_per_lobby_flows_to_next_stage(self):
        self._competition(16)
        self._tft(advancement_mode="PER_LOBBY", advancement_count=3)
        self._tft(2)
        self.assertEqual(_configured_incoming_count(self.competition, 2), 6)
        rows = validate_stage_plan(self.competition)
        self.assertEqual([r["incoming_count"] for r in rows], [16, 6])
        self.assertEqual([r["outgoing_count"] for r in rows], [6, None])

    def test_carry_points_rules(self):
        self._competition(16)
        with self.assertRaises(ValidationError):
            self._tft(carry_points=True)
        self.assertFalse(self.competition.stages.exists())
        self._tft(advancement_mode="OVERALL", advancement_count=8)
        second = self._tft(2, carry_points=True, tiebreak_preset="RIOT")
        second.refresh_from_db()
        self.assertTrue(second.tft_carry_points)
        self.assertEqual(second.tft_tiebreak_preset, "RIOT")
        with self.assertRaises(ValidationError):
            self._tft(2, tiebreak_preset="OTHER")
        self.assertEqual(
            [r["incoming_count"] for r in validate_stage_plan(self.competition)],
            [16, 8],
        )

    def test_carry_after_non_tft_rejected(self):
        self._competition(16)
        self._elimination(1, 8)
        with self.assertRaises(ValidationError):
            self._tft(2, carry_points=True)

    def test_points_mismatch_warns(self):
        self._competition(16)
        first = self._tft(advancement_mode="OVERALL", advancement_count=8)
        self.assertEqual(tft_points_warning(first), "")
        same = self._tft(2, carry_points=True)
        self.assertEqual(tft_points_warning(same), "")
        mismatched = self._tft(2, carry_points=True, points=[10, 8, 6, 4, 3, 2, 1, 0])
        self.assertNotEqual(tft_points_warning(mismatched), "")
        # Without carrying, differing tables are independent.
        independent = self._tft(2, points=[10, 8, 6, 4, 3, 2, 1, 0])
        self.assertEqual(tft_points_warning(independent), "")

    def test_warning_walks_back_through_carry_chain(self):
        self._competition(16)
        self._tft(advancement_mode="OVERALL", advancement_count=12)
        self._tft(
            2,
            carry_points=True,
            advancement_mode="OVERALL",
            advancement_count=8,
        )
        third = self._tft(3, carry_points=True, points=[10, 8, 6, 4, 3, 2, 1, 0])
        self.assertNotEqual(tft_points_warning(third), "")

    def test_outgoing_must_be_valid_next_field(self):
        self._competition(16)
        self._tft(advancement_mode="OVERALL", advancement_count=10)
        self._tft(2)
        with self.assertRaises(ValidationError):
            validate_stage_plan(self.competition)
        self._tft(1, advancement_mode="OVERALL", advancement_count=12)
        self.assertEqual(
            [r["outgoing_count"] for r in validate_stage_plan(self.competition)],
            [12, None],
        )

    def test_overall_advancement_cannot_exceed_field(self):
        self._competition(8)
        self._tft(advancement_mode="OVERALL", advancement_count=9)
        self._tft(2)
        with self.assertRaises(ValidationError):
            validate_stage_plan(self.competition)

    def test_final_stage_needs_no_advancement(self):
        self._competition(16)
        self._tft()
        rows = validate_stage_plan(self.competition)
        self.assertEqual(rows[0]["outgoing_count"], None)
        self.assertEqual(rows[0]["ordinary_match_count"], 2 * 6)
        self._tft(advancement_mode="OVERALL", advancement_count=8)
        with self.assertRaises(ValidationError):
            validate_stage_plan(self.competition)

    def test_non_final_needs_advancement_mode(self):
        self._competition(16)
        self._tft()
        self._tft(2)
        with self.assertRaises(ValidationError):
            validate_stage_plan(self.competition)

    def test_settings_locked_after_first_publication(self):
        self._competition(16)
        first = self._tft()
        Stage.objects.filter(pk=first.pk).update(published_at=timezone.now())
        with self.assertRaises(ValidationError):
            self._tft(name="Renamed")

    def test_changing_format_clears_tft_fields(self):
        self._competition(16)
        changes = (
            ("SWISS_FIXED", lambda: self._swiss(1)),
            ("ROUND_ROBIN", lambda: self._rr(1, [("A", None, 2)])),
            ("SINGLE_ELIMINATION", lambda: self._elimination(1)),
        )
        for expected, reconfigure in changes:
            with self.subTest(format=expected):
                self._tft(
                    carry_points=False,
                    advancement_mode="PER_LOBBY",
                    advancement_count=2,
                    tiebreak_preset="RIOT",
                )
                stage = reconfigure()
                stage.refresh_from_db()
                self.assertEqual(stage.format, expected)
                for field, value in NON_TFT_STAGE_FIELDS.items():
                    self.assertEqual(getattr(stage, field), value, field)
        self.assertEqual(self.competition.stages.count(), 1)

    def test_changing_format_clears_carry_points(self):
        self._competition(16)
        self._tft(advancement_mode="OVERALL", advancement_count=8)
        self._tft(2, carry_points=True)
        stage = self._swiss(2, advancement_count=4)
        stage.refresh_from_db()
        self.assertFalse(stage.tft_carry_points)
