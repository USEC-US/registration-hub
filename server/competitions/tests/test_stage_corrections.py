from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase

from competitions.commands import (
    apply_correction,
    preview_correction,
    publish_draw,
    schedule_match,
)
from competitions.models import Match, StageDraw
from competitions.tests import test_handoffs as fixtures


class StageCorrectionTests(TestCase):
    setUp = fixtures.HandoffTests.setUp
    _registration = fixtures.HandoffTests._registration
    _chain = fixtures.HandoffTests._chain
    _finish = fixtures.HandoffTests._finish

    def _played_destination(self):
        from competitions.handoff_commands import generate_next_stage_draw

        source, destination = self._chain()
        self._finish(source)
        draw = generate_next_stage_draw(
            actor=self.actor,
            stage_id=destination.pk,
            expected_revision=self.competition.revision,
        )
        self.competition.refresh_from_db()
        publish_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            stage_id=destination.pk,
            expected_revision=self.competition.revision,
        )
        self._finish(draw)
        return source, draw

    def test_unchanged_valid_qualifiers_preserve_played_successor(self):
        source, destination = self._played_destination()
        match = Match.objects.filter(round__draw=source).order_by("-pk").first()
        saved = list(
            Match.objects.filter(round__draw=destination).values_list(
                "pk", "side_one_score", "side_two_score"
            )
        )
        before = destination.source_fingerprint
        preview = preview_correction(
            actor=self.actor,
            match_id=match.pk,
            expected_revision=self.competition.revision,
            outcome="FORFEIT",
            winner_position=2,
        )
        self.assertEqual(
            preview["handoff_impact"]["retained_draw_ids"], [destination.pk]
        )
        apply_correction(
            actor=self.actor,
            token=preview["token"],
            internal_reason="Correct terminal result",
        )
        destination.refresh_from_db()
        self.assertEqual(destination.state, "PUBLISHED")
        self.assertNotEqual(destination.source_fingerprint, before)
        self.assertEqual(
            list(
                Match.objects.filter(round__draw=destination).values_list(
                    "pk", "side_one_score", "side_two_score"
                )
            ),
            saved,
        )

    def test_unchanged_set_but_reopened_source_retires_suffix_and_preserves_scores(
        self,
    ):
        source, destination = self._played_destination()
        match = Match.objects.filter(round__draw=source).order_by("pk").first()
        played = Match.objects.filter(round__draw=destination, outcome="PLAYED").first()
        scores = (played.side_one_score, played.side_two_score)
        preview = preview_correction(
            actor=self.actor,
            match_id=match.pk,
            expected_revision=self.competition.revision,
            outcome="PLAYED",
            side_one_score=0,
            side_two_score=1,
        )
        self.assertEqual(
            preview["handoff_impact"]["superseded_draw_ids"], [destination.pk]
        )
        self.assertTrue(preview["handoff_impact"]["reset_matches"])
        apply_correction(
            actor=self.actor,
            token=preview["token"],
            internal_reason="Replay changed path",
        )
        destination.refresh_from_db()
        played.refresh_from_db()
        self.assertEqual(destination.state, StageDraw.State.SUPERSEDED)
        self.assertEqual((played.side_one_score, played.side_two_score), scores)
        destination.stage.refresh_from_db()
        self.assertEqual(destination.stage.status, "AWAITING")
        self.assertIsNotNone(destination.stage.published_at)
        self.competition.refresh_from_db()
        with self.assertRaises(ValidationError):
            schedule_match(
                actor=self.actor,
                match_id=played.pk,
                expected_revision=self.competition.revision,
                scheduled_at=None,
            )
        with self.assertRaises(ValidationError):
            preview_correction(
                actor=self.actor,
                match_id=played.pk,
                expected_revision=self.competition.revision,
                outcome="PLAYED",
                side_one_score=1,
                side_two_score=0,
            )

    def test_suffix_retirement_rolls_back_with_history_failure(self):
        source, destination = self._played_destination()
        match = Match.objects.filter(round__draw=source).first()
        preview = preview_correction(
            actor=self.actor,
            match_id=match.pk,
            expected_revision=self.competition.revision,
            outcome="PLAYED",
            side_one_score=0,
            side_two_score=1,
        )
        with (
            patch(
                "competitions.match_corrections._record_change",
                side_effect=RuntimeError("history failed"),
            ),
            self.assertRaises(RuntimeError),
        ):
            apply_correction(
                actor=self.actor, token=preview["token"], internal_reason="Correction"
            )
        destination.refresh_from_db()
        match.refresh_from_db()
        self.assertEqual(destination.state, "PUBLISHED")
        self.assertEqual(match.side_one_score, 1)

    def test_changed_qualifiers_retire_two_played_successors_atomically(self):
        from competitions.handoff_commands import generate_next_stage_draw

        source, second = self._chain(
            formats=("SINGLE_ELIMINATION", "SINGLE_ELIMINATION", "SINGLE_ELIMINATION"),
            advance_count=2,
        )
        draws = []
        self._finish(source)
        for stage in (second, self.competition.stages.get(sequence=3)):
            draw = generate_next_stage_draw(
                actor=self.actor,
                stage_id=stage.pk,
                expected_revision=self.competition.revision,
            )
            self.competition.refresh_from_db()
            publish_draw(
                actor=self.actor,
                competition_id=self.competition.pk,
                stage_id=stage.pk,
                expected_revision=self.competition.revision,
            )
            self._finish(draw)
            draws.append(draw)
        ids = [draw.pk for draw in draws]
        matches = Match.objects.filter(round__draw_id__in=ids)
        saved = list(
            matches.values_list(
                "pk", "side_one_score", "side_two_score", "applied_series_length"
            )
        )
        source_match = Match.objects.filter(round__draw=source).order_by("pk").first()
        preview = preview_correction(
            actor=self.actor,
            match_id=source_match.pk,
            expected_revision=self.competition.revision,
            outcome="PLAYED",
            side_one_score=0,
            side_two_score=1,
        )
        self.assertEqual(preview["handoff_impact"]["superseded_draw_ids"], ids)
        apply_correction(
            actor=self.actor,
            token=preview["token"],
            internal_reason="Correct the qualifier",
        )
        self.assertEqual(
            StageDraw.objects.filter(pk__in=ids, state="SUPERSEDED").count(), 2
        )
        self.assertEqual(
            list(
                matches.values_list(
                    "pk", "side_one_score", "side_two_score", "applied_series_length"
                )
            ),
            saved,
        )

    def test_invalidated_manual_tie_retires_suffix_even_with_same_resolved_set(self):
        from competitions.commands import finalize_match
        from competitions.handoff_commands import generate_next_stage_draw
        from competitions.qualification import stage_qualification
        from competitions.round_robin_commands import (
            configure_round_robin,
            confirm_group_tie,
            group_standings,
            preview_group_tie,
            save_round_robin_draw,
        )

        source, destination = self._chain(
            source_format="ROUND_ROBIN", size=3, advance_count=2, publish=False
        )
        configure_round_robin(
            actor=self.actor,
            competition_id=self.competition.pk,
            expected_revision=self.competition.revision,
            name="Stage1",
            meetings=1,
            series_mode="FIXED_GAMES",
            default_series_length=2,
            win_points=3,
            draw_points=1,
            loss_points=0,
            tiebreaks=[],
        )
        self.competition.refresh_from_db()
        source = save_round_robin_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            expected_revision=self.competition.revision,
            group_specs=[("A", 2)],
            ordered_entrant_ids=list(
                source.entries.values_list("entrant_id", flat=True)
            ),
        )
        self.competition.refresh_from_db()
        publish_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            expected_revision=self.competition.revision,
        )
        ordinary = list(Match.objects.filter(round__draw=source).order_by("pk"))
        for match in ordinary:
            self.competition.refresh_from_db()
            finalize_match(
                actor=self.actor,
                match_id=match.pk,
                expected_revision=self.competition.revision,
                outcome="PLAYED",
                side_one_score=1,
                side_two_score=1,
            )
        self.competition.refresh_from_db()
        group = source.groups.get()
        tie = group_standings(group)["cutoff_ties"][0]
        preview = preview_group_tie(
            actor=self.actor,
            group_id=group.pk,
            expected_revision=self.competition.revision,
            tied_entry_ids=tie["entry_ids"],
            method="MANUAL",
            ordered_entry_ids=tie["entry_ids"],
        )
        confirm_group_tie(
            actor=self.actor, token=preview["token"], internal_reason="Cutoff choice"
        )
        before = set(stage_qualification(source)["qualifier_entry_ids"])
        self.competition.refresh_from_db()
        draw = generate_next_stage_draw(
            actor=self.actor,
            stage_id=destination.pk,
            expected_revision=self.competition.revision,
        )
        self.competition.refresh_from_db()
        publish_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            stage_id=destination.pk,
            expected_revision=self.competition.revision,
        )
        self._finish(draw)
        match = ordinary[0]
        self.assertIn(match.slots.get(position=1).resolved_entry_id, before)
        self.assertNotIn(match.slots.get(position=2).resolved_entry_id, before)
        preview = preview_correction(
            actor=self.actor,
            match_id=match.pk,
            expected_revision=self.competition.revision,
            outcome="PLAYED",
            side_one_score=2,
            side_two_score=0,
        )
        self.assertEqual(set(preview["group_impact"]["after"]["qualifiers"]), before)
        self.assertEqual(preview["handoff_impact"]["superseded_draw_ids"], [draw.pk])
        self.assertEqual(preview["handoff_impact"]["retained_draw_ids"], [])

    def test_unchanged_membership_refreshes_chain_and_preserves_played_history(self):
        from competitions.handoff_commands import (
            generate_next_stage_draw,
            validate_draw_source,
        )
        from competitions.qualification import stage_qualification

        source, second = self._chain(
            formats=("SINGLE_ELIMINATION", "SINGLE_ELIMINATION", "SINGLE_ELIMINATION"),
            advance_count=2,
        )
        self._finish(source)
        draws = []
        for stage in (second, self.competition.stages.get(sequence=3)):
            draw = generate_next_stage_draw(
                actor=self.actor,
                stage_id=stage.pk,
                expected_revision=self.competition.revision,
            )
            self.competition.refresh_from_db()
            publish_draw(
                actor=self.actor,
                competition_id=self.competition.pk,
                stage_id=stage.pk,
                expected_revision=self.competition.revision,
            )
            self._finish(draw)
            draws.append(draw)
        saved = list(
            Match.objects.filter(round__draw__in=draws)
            .order_by("pk")
            .values_list("pk", "side_one_score", "side_two_score", "winner_id")
        )
        before = [d.source_fingerprint for d in draws]
        preview = preview_correction(
            actor=self.actor,
            match_id=Match.objects.filter(round__draw=source)
            .order_by("-pk")
            .first()
            .pk,
            expected_revision=self.competition.revision,
            outcome="FORFEIT",
            winner_position=2,
        )
        self.assertEqual(
            preview["handoff_impact"]["retained_draw_ids"], [d.pk for d in draws]
        )
        apply_correction(
            actor=self.actor,
            token=preview["token"],
            internal_reason="Correct terminal result",
        )
        for draw in draws:
            draw.refresh_from_db()
            self.assertEqual(draw.state, "PUBLISHED")
            validate_draw_source(draw)
        self.assertNotEqual(draws[0].source_fingerprint, before[0])
        self.assertEqual(draws[1].source_fingerprint, before[1])
        self.assertEqual(
            draws[0].source_fingerprint, stage_qualification(source)["fingerprint"]
        )
        self.assertEqual(
            list(
                Match.objects.filter(round__draw__in=draws)
                .order_by("pk")
                .values_list("pk", "side_one_score", "side_two_score", "winner_id")
            ),
            saved,
        )
