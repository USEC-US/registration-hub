from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from config.organizers import require_organizer

from .command_support import (
    _check_revision,
    _lock_competition,
    _record_change,
    _validate_series_length,
)
from .models import (
    Competition,
    CompetitionEntrant,
    Match,
    MatchSlot,
    Round,
    Stage,
    StageDraw,
    StageEntry,
    TieResolution,
)
from .result_projection import (
    _automatic_result,
    _ordered_matches,
    _routed_entry_id,
    apply_elimination_projection,
    project_elimination_results,
)


def _resolve_automatic_matches(draw: StageDraw) -> dict | None:
    if draw.stage.format == Stage.Format.ROUND_ROBIN:
        return
    if draw.stage.format in (
        Stage.Format.SINGLE_ELIMINATION,
        Stage.Format.DOUBLE_ELIMINATION,
    ):
        from .lifecycle_commands import (
            apply_removal_projection,
            project_removal_results,
        )

        if not draw.entries.exclude(
            entrant__status=CompetitionEntrant.Status.ACTIVE
        ).exists():
            apply_elimination_projection(
                draw, project_elimination_results(draw, result_updates={})
            )
            return {}
        return apply_removal_projection(draw, project_removal_results(draw))
    now = timezone.now()
    is_swiss = draw.stage.format in (
        Stage.Format.SWISS_FIXED,
        Stage.Format.SWISS_THRESHOLD,
    )
    for match in _ordered_matches(draw, include_drafts=not is_swiss):
        if match.status in (
            Match.Status.FINAL,
            Match.Status.CONDITIONAL,
            Match.Status.NOT_REQUIRED,
        ):
            continue
        result = _automatic_result(
            match.status,
            list(
                match.slots.order_by("position").values_list(
                    "is_resolved", "resolved_entry_id"
                )
            ),
        )
        if result is None:
            continue
        match.status = Match.Status.FINAL
        match.outcome, match.winner_id = result
        match.completed_at = now
        match.side_one_score = match.side_two_score = None
        match.save(
            update_fields=(
                "status",
                "outcome",
                "winner",
                "completed_at",
                "side_one_score",
                "side_two_score",
            )
        )
        _propagate_completed_match(match)


def _losing_entry_id(match: Match) -> int | None:
    return _routed_entry_id(
        match.outcome,
        match.winner_id,
        match.slots.order_by("position").values_list("resolved_entry_id", flat=True),
        MatchSlot.SourceOutcome.LOSER,
    )


def _propagate_completed_match(match: Match) -> None:
    if match.round.draw.stage.format in (
        Stage.Format.SINGLE_ELIMINATION,
        Stage.Format.DOUBLE_ELIMINATION,
    ):
        return
    MatchSlot.objects.filter(
        source_match=match, source_outcome=MatchSlot.SourceOutcome.WINNER
    ).update(is_resolved=True, resolved_entry=match.winner)
    MatchSlot.objects.filter(
        source_match=match, source_outcome=MatchSlot.SourceOutcome.LOSER
    ).update(is_resolved=True, resolved_entry_id=_losing_entry_id(match))


def _match_competition_id(match_id: int) -> int:
    return Match.objects.values_list(
        "round__draw__stage__competition_id", flat=True
    ).get(pk=match_id)


def _lock_match(match_id: int) -> tuple[Competition, Match]:
    competition = _lock_competition(_match_competition_id(match_id))
    match = (
        Match.objects.select_for_update()
        .select_related("round__draw__stage")
        .get(pk=match_id)
    )
    list(MatchSlot.objects.select_for_update().filter(match=match).order_by("position"))
    if match.round.draw.state != StageDraw.State.PUBLISHED:
        raise ValidationError("Only published matches can be operated.")
    _check_current_tie_match(match)
    _validate_threshold_match(match)
    return competition, match


def _validate_threshold_match(match):
    if match.round.draw.stage.format == Stage.Format.SWISS_THRESHOLD:
        if match.effective_series_mode != Stage.SeriesMode.BEST_OF:
            raise ValidationError("Threshold Swiss requires decisive best-of matches.")
        _validate_series_length(
            match.effective_series_mode, match.effective_series_length
        )


def _check_current_tie_match(match):
    if match.round.state != Round.State.PUBLISHED:
        raise ValidationError("Only current published rounds can be operated.")
    if (
        match.round.tie_resolution_id
        and match.round.tie_resolution.state == TieResolution.State.SUPERSEDED
    ):
        raise ValidationError(
            "Superseded tie contests are historical and cannot be operated."
        )


def schedule_match(
    *, actor, match_id: int, expected_revision: int, scheduled_at
) -> Match:
    require_organizer(actor, "competitions.change_match")
    with transaction.atomic():
        competition, match = _lock_match(match_id)
        _check_revision(competition, expected_revision)
        if match.status not in (
            Match.Status.PENDING,
            Match.Status.CONDITIONAL,
            Match.Status.NOT_REQUIRED,
        ):
            raise ValidationError("Only an unstarted match can be rescheduled.")
        match.scheduled_at = scheduled_at
        match.save(update_fields=("scheduled_at",))
        _record_change(
            competition,
            actor=actor,
            kind="match_scheduled",
            private_data={"match_id": match.pk},
            public_data={
                "kind": "match_scheduled",
                "match_id": match.pk,
                "match_code": match.code,
                "scheduled_at": scheduled_at.isoformat() if scheduled_at else None,
            },
        )
        return match


def set_round_series_length(
    *, actor, round_id: int, expected_revision: int, series_length: int | None
) -> Round:
    require_organizer(actor, "competitions.change_match")
    competition_id = Round.objects.values_list(
        "draw__stage__competition_id", flat=True
    ).get(pk=round_id)
    with transaction.atomic():
        competition = _lock_competition(competition_id)
        _check_revision(competition, expected_revision)
        round_ = (
            Round.objects.select_for_update()
            .select_related("draw__stage")
            .get(pk=round_id)
        )
        if (
            round_.draw.state != StageDraw.State.PUBLISHED
            or round_.state != Round.State.PUBLISHED
        ):
            raise ValidationError("Only a published round can be changed.")
        if (
            round_.tie_resolution_id
            and round_.tie_resolution.state == TieResolution.State.SUPERSEDED
        ):
            raise ValidationError("Superseded tie rounds are historical.")
        inherited_length = (
            series_length
            if series_length is not None
            else round_.draw.stage.default_series_length
        )
        if (
            round_.draw.stage.format == Stage.Format.SWISS_THRESHOLD
            and (round_.series_mode_override or round_.draw.stage.series_mode)
            != Stage.SeriesMode.BEST_OF
        ):
            raise ValidationError("Threshold Swiss requires decisive best-of matches.")
        _validate_series_length(
            round_.series_mode_override or round_.draw.stage.series_mode,
            inherited_length,
        )
        if (
            round_.matches.filter(
                started_at__isnull=False,
                series_length_override__isnull=True,
            )
            .exclude(applied_series_length=inherited_length)
            .exists()
        ):
            raise ValidationError("This change would reinterpret a started match.")
        round_.series_length_override = series_length
        round_.save(update_fields=("series_length_override",))
        _record_change(
            competition,
            actor=actor,
            kind="round_series_length_changed",
            private_data={"round_id": round_.pk, "series_length": series_length},
            public_data={
                "kind": "round_series_length_changed",
                "round_id": round_.pk,
                "series_length": series_length,
            },
        )
        return round_


def set_match_series_length(
    *, actor, match_id: int, expected_revision: int, series_length: int | None
) -> Match:
    require_organizer(actor, "competitions.change_match")
    with transaction.atomic():
        competition, match = _lock_match(match_id)
        _check_revision(competition, expected_revision)
        if match.started_at is not None:
            raise ValidationError("A started match keeps its applied series length.")
        _validate_series_length(
            match.effective_series_mode,
            series_length
            if series_length is not None
            else match.round.series_length_override
            or match.round.draw.stage.default_series_length,
        )
        match.series_length_override = series_length
        match.save(update_fields=("series_length_override",))
        _record_change(
            competition,
            actor=actor,
            kind="match_series_length_changed",
            private_data={"match_id": match.pk, "series_length": series_length},
            public_data={
                "kind": "match_series_length_changed",
                "match_id": match.pk,
                "match_code": match.code,
                "series_length": series_length,
            },
        )
        return match


def _playable_slots(match: Match) -> list[MatchSlot]:
    if match.status in (Match.Status.CONDITIONAL, Match.Status.NOT_REQUIRED):
        raise ValidationError("An inactive reset final cannot be played.")
    slots = list(
        match.slots.select_related("resolved_entry__entrant").order_by("position")
    )
    if len(slots) != 2 or not all(
        slot.is_resolved and slot.resolved_entry_id for slot in slots
    ):
        raise ValidationError("Both match entrants must be resolved before play.")
    return slots


def start_match(*, actor, match_id: int, expected_revision: int) -> Match:
    require_organizer(actor, "competitions.change_match")
    with transaction.atomic():
        competition, match = _lock_match(match_id)
        _check_revision(competition, expected_revision)
        if match.status != Match.Status.PENDING:
            raise ValidationError("Only a pending match can start.")
        _playable_slots(match)
        now = timezone.now()
        match.status = Match.Status.LIVE
        match.started_at = now
        match.applied_series_mode = match.effective_series_mode
        match.applied_series_length = match.effective_series_length
        match.save(
            update_fields=(
                "status",
                "started_at",
                "applied_series_mode",
                "applied_series_length",
            )
        )
        stage = match.round.draw.stage
        stage.status = Stage.Status.IN_PROGRESS
        stage.save(update_fields=("status",))
        _record_change(
            competition,
            actor=actor,
            kind="match_started",
            private_data={"match_id": match.pk},
            public_data={
                "kind": "match_started",
                "match_id": match.pk,
                "match_code": match.code,
            },
        )
        return match


def save_match_progress(
    *,
    actor,
    match_id: int,
    expected_revision: int,
    side_one_score: int,
    side_two_score: int,
) -> Match:
    require_organizer(actor, "competitions.change_match")
    with transaction.atomic():
        competition, match = _lock_match(match_id)
        _check_revision(competition, expected_revision)
        if match.status == Match.Status.FINAL:
            raise ValidationError("A final match must be corrected instead.")
        _playable_slots(match)
        length = match.applied_series_length or match.effective_series_length
        target = length // 2 + 1
        _validate_scores(side_one_score, side_two_score)
        terminal = (
            side_one_score + side_two_score >= length
            if match.effective_series_mode == Stage.SeriesMode.FIXED_GAMES
            else max(side_one_score, side_two_score) >= target
        )
        if terminal:
            raise ValidationError("A terminal score must be finalized.")
        now = timezone.now()
        match.status = Match.Status.LIVE
        match.started_at = match.started_at or now
        match.applied_series_mode = match.effective_series_mode
        match.applied_series_length = length
        match.side_one_score = side_one_score
        match.side_two_score = side_two_score
        match.save(
            update_fields=(
                "status",
                "started_at",
                "applied_series_length",
                "applied_series_mode",
                "side_one_score",
                "side_two_score",
            )
        )
        stage = match.round.draw.stage
        stage.status = Stage.Status.IN_PROGRESS
        stage.save(update_fields=("status",))
        _record_change(
            competition,
            actor=actor,
            kind="match_progress_saved",
            private_data={"match_id": match.pk},
            public_data={
                "kind": "match_progress_saved",
                "match_id": match.pk,
                "match_code": match.code,
                "side_one_score": side_one_score,
                "side_two_score": side_two_score,
            },
        )
        return match


def _validate_scores(one, two, *, allow_empty=False):
    for score in (one, two):
        if score is None and allow_empty:
            continue
        if type(score) is not int or not 0 <= score <= 32767:
            raise ValidationError(
                "Scores must be nonnegative integers within the supported range."
            )


def _validate_result(
    match: Match,
    *,
    outcome: str,
    side_one_score: int | None,
    side_two_score: int | None,
    winner_position: int | None,
) -> tuple[StageEntry | None, int | None, int | None]:
    _validate_threshold_match(match)
    slots = _playable_slots(match)
    if outcome == Match.Outcome.PLAYED:
        _validate_scores(side_one_score, side_two_score)
        length = match.effective_series_length
        if match.effective_series_mode == Stage.SeriesMode.FIXED_GAMES:
            if side_one_score + side_two_score != length:
                raise ValidationError(
                    "A fixed-game final must contain exactly the configured games."
                )
            winner_position = (
                None
                if side_one_score == side_two_score
                else 1
                if side_one_score > side_two_score
                else 2
            )
        else:
            target = length // 2 + 1
            if (
                max(side_one_score, side_two_score) != target
                or min(side_one_score, side_two_score) >= target
            ):
                raise ValidationError(
                    "A final best-of score must have one winner at the win target."
                )
            winner_position = 1 if side_one_score > side_two_score else 2
    elif outcome == Match.Outcome.FORFEIT:
        if winner_position not in (1, 2):
            raise ValidationError("Choose the forfeit winner.")
        _validate_scores(side_one_score, side_two_score, allow_empty=True)
    elif outcome == Match.Outcome.DOUBLE_FORFEIT:
        winner_position = None
        _validate_scores(side_one_score, side_two_score, allow_empty=True)
    else:
        raise ValidationError("Choose a supported final outcome.")
    winner = slots[winner_position - 1].resolved_entry if winner_position else None
    return winner, side_one_score, side_two_score


def _update_stage_completion(draw: StageDraw) -> None:
    if draw.stage.format in (Stage.Format.SWISS_FIXED, Stage.Format.SWISS_THRESHOLD):
        from .swiss_commands import update_swiss_completion

        update_swiss_completion(draw.stage, draw)
        return
    if draw.stage.format == Stage.Format.ROUND_ROBIN:
        from .round_robin_commands import update_round_robin_completion

        update_round_robin_completion(draw)
        return
    if draw.stage.format == Stage.Format.TFT:
        from .tft_standings import update_tft_completion

        update_tft_completion(draw)
        return
    stage = draw.stage
    finals = Match.objects.filter(round__draw=draw)
    if stage.format == Stage.Format.DOUBLE_ELIMINATION:
        finals = finals.filter(round__section=Round.Section.FINALS)
        reset = finals.filter(round__number=2).first()
        final = (
            reset
            if stage.grand_final_policy == Stage.GrandFinalPolicy.RESET
            and reset
            and reset.status
            in (Match.Status.PENDING, Match.Status.LIVE, Match.Status.FINAL)
            else finals.get(round__number=1)
        )
    else:
        final = (
            finals.filter(round__section=Round.Section.NORMAL)
            .order_by("-round__number", "number")
            .first()
        )
    if final and final.status == Match.Status.FINAL:
        stage.status = Stage.Status.COMPLETE
        stage.champion = final.winner.entrant if final.winner_id else None
        stage.completed_without_champion = final.winner_id is None
        stage.completed_at = final.completed_at or timezone.now()
    else:
        stage.status = (
            Stage.Status.IN_PROGRESS
            if Match.objects.filter(round__draw=draw, started_at__isnull=False).exists()
            else Stage.Status.READY
        )
        stage.champion = None
        stage.completed_without_champion = False
        stage.completed_at = None
    if stage.advancement_count is not None:
        from .qualification import stage_qualification

        qualification = stage_qualification(draw)
        for resolution_id, status in qualification["resolution_states"].items():
            TieResolution.objects.filter(pk=resolution_id).update(
                state=status,
                confirmed_at=timezone.now() if status == "CONFIRMED" else None,
            )
        if qualification["qualification_state"] != "RESOLVED":
            stage.status = (
                Stage.Status.AWAITING
                if qualification["qualification_state"]
                in ("AWAITING_RESOLUTION", "BLOCKED")
                else Stage.Status.IN_PROGRESS
            )
            stage.completed_at = None
    stage.save(
        update_fields=(
            "status",
            "champion",
            "completed_without_champion",
            "completed_at",
        )
    )


def finalize_match(
    *,
    actor,
    match_id: int,
    expected_revision: int,
    outcome: str,
    side_one_score: int | None = None,
    side_two_score: int | None = None,
    winner_position: int | None = None,
) -> Match:
    require_organizer(actor, "competitions.change_match")
    with transaction.atomic():
        competition, match = _lock_match(match_id)
        _check_revision(competition, expected_revision)
        if match.status == Match.Status.FINAL:
            raise ValidationError("This match is already final.")
        winner, side_one_score, side_two_score = _validate_result(
            match,
            outcome=outcome,
            side_one_score=side_one_score,
            side_two_score=side_two_score,
            winner_position=winner_position,
        )
        now = timezone.now()
        match.status = Match.Status.FINAL
        match.started_at = match.started_at or now
        match.completed_at = now
        match.applied_series_mode = match.effective_series_mode
        match.applied_series_length = (
            match.applied_series_length or match.effective_series_length
        )
        match.side_one_score = side_one_score
        match.side_two_score = side_two_score
        match.outcome = outcome
        match.winner = winner
        match.save(
            update_fields=(
                "status",
                "started_at",
                "completed_at",
                "applied_series_length",
                "applied_series_mode",
                "side_one_score",
                "side_two_score",
                "outcome",
                "winner",
            )
        )
        _propagate_completed_match(match)
        removal_effects = _resolve_automatic_matches(match.round.draw) or {}
        _update_stage_completion(match.round.draw)
        _record_change(
            competition,
            actor=actor,
            kind="match_finalized",
            private_data={"match_id": match.pk, "removal_effects": removal_effects},
            public_data={
                "kind": "match_finalized",
                "match_id": match.pk,
                "match_code": match.code,
                "side_one_score": side_one_score,
                "side_two_score": side_two_score,
                "outcome": outcome,
                "winner": winner.entrant.display_name if winner else None,
            },
        )
        return match
