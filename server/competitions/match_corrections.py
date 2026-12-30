from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from config.organizers import require_organizer

from .command_support import (
    _check_revision,
    _match_snapshot,
    _record_change,
    _supersede_ties,
)
from .match_commands import (
    _check_current_tie_match,
    _lock_match,
    _propagate_completed_match,
    _resolve_automatic_matches,
    _update_stage_completion,
    _validate_result,
)
from .models import (
    Match,
    MatchSlot,
    Round,
    Stage,
    StageDraw,
    StageEntry,
    TieResolution,
)

CORRECTION_SALT = "competitions.correction"


def _correction_payload(
    match: Match,
    *,
    competition_revision: int,
    outcome: str,
    side_one_score: int | None,
    side_two_score: int | None,
    winner_position: int | None,
) -> tuple[dict, StageEntry | None, list[Match]]:
    if match.round.draw.state != StageDraw.State.PUBLISHED:
        raise ValidationError("Only current published matches can be corrected.")
    _check_current_tie_match(match)
    if match.status != Match.Status.FINAL or match.outcome in (
        Match.Outcome.BYE,
        Match.Outcome.EMPTY,
    ):
        raise ValidationError("Only an entered final result can be corrected.")
    winner, side_one_score, side_two_score = _validate_result(
        match,
        outcome=outcome,
        side_one_score=side_one_score,
        side_two_score=side_two_score,
        winner_position=winner_position,
    )
    group_impact = None
    swiss_impact = None
    is_swiss = match.round.draw.stage.format in (
        Stage.Format.SWISS_FIXED,
        Stage.Format.SWISS_THRESHOLD,
    )
    if match.round.draw.stage.format == Stage.Format.ROUND_ROBIN:
        from .round_robin_commands import project_group_correction

        group_impact = project_group_correction(
            match,
            outcome=outcome,
            side_one_score=side_one_score,
            side_two_score=side_two_score,
            winner_entry_id=winner.pk if winner else None,
        )
        affected, impacts, reset_changes, projected = [], [], [], {}
    elif is_swiss:
        affected, impacts, reset_changes, projected = [], [], [], {}
    else:
        from .lifecycle_commands import project_removal_results

        projection = project_removal_results(
            match.round.draw,
            result_updates={
                match.pk: {
                    "status": Match.Status.FINAL,
                    "outcome": outcome,
                    "winner_id": winner.pk if winner else None,
                    "side_one_score": side_one_score,
                    "side_two_score": side_two_score,
                }
            },
        )
        affected = list(
            Match.objects.filter(
                pk__in=[pk for pk in projection["changed_match_ids"] if pk != match.pk]
            )
            .select_related("round__draw__stage")
            .order_by("pk")
        )
        impacts = [i for i in projection["match_impacts"] if i["match_id"] != match.pk]
        reset_changes = projection["reset_final_changes"]
        projected = projection["matches"]
    from .handoff_commands import project_handoff_corrections
    from .qualification import stage_qualification

    projected.setdefault(match.pk, {}).update(
        status="FINAL",
        outcome=outcome,
        side_one_score=side_one_score,
        side_two_score=side_two_score,
        winner_id=winner.pk if winner else None,
    )
    if is_swiss:
        from .qualification import projected_fixture_matches
        from .swiss_corrections import project_swiss_correction

        projected = projected_fixture_matches(match.round.draw, projected)
        swiss_impact = project_swiss_correction(
            match.round.draw, projected_matches=projected
        )
        current_ids = set(swiss_impact["current_match_ids"])
        projected = [m for m in projected if m.pk in current_ids]
    qualification = stage_qualification(match.round.draw, projected_matches=projected)
    handoff_impact = project_handoff_corrections(
        match.round.draw,
        projected_qualification=qualification,
        source_needs_replay=qualification["qualification_state"] == "PROVISIONAL",
    )
    invalidated_ties = []
    if match.round.draw.stage.format != Stage.Format.ROUND_ROBIN:
        active = list(
            match.round.draw.tie_resolutions.exclude(state="SUPERSEDED").values_list(
                "pk", flat=True
            )
        )
        invalidated_ties = [
            pk for pk in active if pk not in qualification["resolution_states"]
        ]
    payload = {
        "competition_id": match.round.draw.stage.competition_id,
        "revision": competition_revision,
        "match_id": match.pk,
        "outcome": outcome,
        "side_one_score": side_one_score,
        "side_two_score": side_two_score,
        "winner_entry_id": winner.pk if winner else None,
        "affected_match_ids": [item.pk for item in affected],
        "before": _match_snapshot(match),
        "match_impacts": impacts,
        "reset_final_changes": reset_changes,
        "group_impact": group_impact,
        "swiss_impact": swiss_impact,
        "handoff_impact": handoff_impact,
        "invalidated_tie_ids": invalidated_ties,
    }
    return payload, winner, affected


def preview_correction(
    *,
    actor,
    match_id: int,
    expected_revision: int,
    outcome: str,
    side_one_score: int | None = None,
    side_two_score: int | None = None,
    winner_position: int | None = None,
) -> dict:
    require_organizer(actor, "competitions.change_match")
    require_organizer(actor, "competitions.change_competition")
    match = Match.objects.select_related(
        "round__draw__stage__competition", "winner__entrant"
    ).get(pk=match_id)
    competition = match.round.draw.stage.competition
    _check_revision(competition, expected_revision)
    payload, winner, affected = _correction_payload(
        match,
        competition_revision=competition.revision,
        outcome=outcome,
        side_one_score=side_one_score,
        side_two_score=side_two_score,
        winner_position=winner_position,
    )
    return _correction_preview_response(match, payload, winner, affected)


def _correction_preview_response(
    match: Match,
    payload: dict,
    winner: StageEntry | None,
    affected: list[Match],
    *,
    token: str | None = None,
) -> dict:
    return {
        "token": token or signing.dumps(payload, salt=CORRECTION_SALT, compress=True),
        "before": _match_snapshot(match),
        "after": {
            **_match_snapshot(match),
            "outcome": payload["outcome"],
            "side_one_score": payload["side_one_score"],
            "side_two_score": payload["side_two_score"],
            "winner": winner.entrant.display_name if winner else None,
        },
        "affected_matches": [_match_snapshot(item) for item in affected],
        "match_impacts": payload["match_impacts"],
        "reset_final_changes": payload["reset_final_changes"],
        "group_impact": payload["group_impact"],
        "swiss_impact": payload["swiss_impact"],
        "handoff_impact": payload["handoff_impact"],
    }


def _load_correction_token(token: str) -> dict:
    try:
        return signing.loads(token, salt=CORRECTION_SALT, max_age=3600)
    except signing.BadSignature as error:
        raise ValidationError(
            "The correction preview is invalid or expired."
        ) from error


def _submitted_winner_position(match: Match, submitted: dict) -> int | None:
    if not submitted["winner_entry_id"]:
        return None
    return next(
        (
            slot.position
            for slot in match.slots.all()
            if slot.resolved_entry_id == submitted["winner_entry_id"]
        ),
        None,
    )


def review_correction_preview(
    *, actor, token: str, expected_match_id: int | None = None
) -> dict:
    require_organizer(actor, "competitions.change_match")
    require_organizer(actor, "competitions.change_competition")
    submitted = _load_correction_token(token)
    if expected_match_id is not None and submitted["match_id"] != expected_match_id:
        raise ValidationError("This correction preview belongs to a different match.")
    match = Match.objects.select_related(
        "round__draw__stage__competition", "winner__entrant"
    ).get(pk=submitted["match_id"])
    competition = match.round.draw.stage.competition
    _check_revision(competition, submitted["revision"])
    current, winner, affected = _correction_payload(
        match,
        competition_revision=competition.revision,
        outcome=submitted["outcome"],
        side_one_score=submitted["side_one_score"],
        side_two_score=submitted["side_two_score"],
        winner_position=_submitted_winner_position(match, submitted),
    )
    if current != submitted:
        raise ValidationError("The correction impact changed. Preview it again.")
    return _correction_preview_response(match, current, winner, affected, token=token)


def apply_correction(
    *,
    actor,
    token: str,
    internal_reason: str,
    expected_match_id: int | None = None,
) -> Match:
    require_organizer(actor, "competitions.change_match")
    require_organizer(actor, "competitions.change_competition")
    if not internal_reason.strip():
        raise ValidationError("An internal correction reason is required.")
    submitted = _load_correction_token(token)
    if expected_match_id is not None and submitted["match_id"] != expected_match_id:
        raise ValidationError("This correction preview belongs to a different match.")
    with transaction.atomic():
        competition, match = _lock_match(submitted["match_id"])
        _check_revision(competition, submitted["revision"])
        list(
            Match.objects.select_for_update()
            .filter(round__draw=match.round.draw)
            .order_by("pk")
        )
        list(
            MatchSlot.objects.select_for_update()
            .filter(match__round__draw=match.round.draw)
            .order_by("pk")
        )
        current, winner, affected = _correction_payload(
            match,
            competition_revision=competition.revision,
            outcome=submitted["outcome"],
            side_one_score=submitted["side_one_score"],
            side_two_score=submitted["side_two_score"],
            winner_position=_submitted_winner_position(match, submitted),
        )
        if current != submitted:
            raise ValidationError("The correction impact changed. Preview it again.")
        before = _match_snapshot(match)
        reset_snapshots = [
            _match_snapshot(item)
            for item in affected
            if item.status in (Match.Status.LIVE, Match.Status.FINAL)
        ]
        public_swiss_impact = None
        if current["swiss_impact"]:
            published_round_ids = list(
                Round.objects.filter(
                    pk__in=current["swiss_impact"]["retired_round_ids"],
                    published_at__isnull=False,
                    draw__published_at__isnull=False,
                )
                .order_by("number", "pk")
                .values_list("pk", flat=True)
            )
            public_swiss_impact = {
                "retired_round_ids": published_round_ids,
                "retired_match_ids": list(
                    Match.objects.filter(round_id__in=published_round_ids)
                    .order_by("pk")
                    .values_list("pk", flat=True)
                ),
            }
            reset_snapshots.extend(
                _match_snapshot(item)
                for item in Match.objects.filter(
                    pk__in=current["swiss_impact"]["played_match_ids"],
                    round_id__in=published_round_ids,
                )
                .select_related("winner__entrant")
                .order_by("pk")
            )
        correction_effects = {}
        if match.round.draw.stage.format in (
            Stage.Format.SINGLE_ELIMINATION,
            Stage.Format.DOUBLE_ELIMINATION,
        ):
            from .lifecycle_commands import (
                apply_removal_projection,
                project_removal_results,
            )

            correction_effects = apply_removal_projection(
                match.round.draw,
                project_removal_results(
                    match.round.draw,
                    result_updates={
                        match.pk: {
                            "status": Match.Status.FINAL,
                            "outcome": submitted["outcome"],
                            "side_one_score": submitted["side_one_score"],
                            "side_two_score": submitted["side_two_score"],
                            "winner_id": winner.pk if winner else None,
                        }
                    },
                ),
            )
        from .lifecycle_commands import invalidate_removal_effect

        invalidate_removal_effect(match)
        match.outcome = submitted["outcome"]
        match.side_one_score = submitted["side_one_score"]
        match.side_two_score = submitted["side_two_score"]
        match.winner = winner
        match.completed_at = timezone.now()
        match.save(
            update_fields=(
                "outcome",
                "side_one_score",
                "side_two_score",
                "winner",
                "completed_at",
            )
        )
        if current["group_impact"]:
            from .round_robin_commands import apply_group_correction_impact

            apply_group_correction_impact(match, current["group_impact"])
        if current["swiss_impact"]:
            from .swiss_corrections import apply_swiss_correction

            apply_swiss_correction(match.round.draw, current["swiss_impact"])
        _supersede_ties(
            TieResolution.objects.filter(pk__in=current["invalidated_tie_ids"])
        )
        from .handoff_commands import apply_handoff_impact, public_handoff_impact

        apply_handoff_impact(current["handoff_impact"])
        _propagate_completed_match(match)
        removal_effects = {
            **correction_effects,
            **(_resolve_automatic_matches(match.round.draw) or {}),
        }
        _update_stage_completion(match.round.draw)
        _record_change(
            competition,
            actor=actor,
            kind="result_corrected",
            internal_reason=internal_reason,
            private_data={
                "match_id": match.pk,
                "before": before,
                "after": _match_snapshot(match),
                "reset_matches": reset_snapshots,
                "reset_final_changes": current["reset_final_changes"],
                "group_impact": current["group_impact"],
                "removal_effects": removal_effects,
                "swiss_impact": current["swiss_impact"],
                "handoff_impact": current["handoff_impact"],
            },
            public_data={
                "kind": "result_corrected",
                "match_id": match.pk,
                "match_code": match.code,
                "before": before,
                "after": _match_snapshot(match),
                "reset_matches": reset_snapshots,
                "reset_final_changes": current["reset_final_changes"],
                "group_impact": current["group_impact"],
                "handoff_impact": public_handoff_impact(current["handoff_impact"]),
                **(
                    {"swiss_impact": public_swiss_impact}
                    if public_swiss_impact is not None
                    else {}
                ),
            },
        )
        return match
