"""TFT stage setup inside the shared competition lock and revision boundary."""

from collections.abc import Sequence

from django.core.exceptions import ValidationError
from django.db import transaction

from config.organizers import require_organizer
from .command_support import (
    _check_revision,
    _lock_competition,
    _record_change,
    _validate_stage_sequence,
)
from .models import Stage
from .stage_commands import _invalidate_drafts
from .tft import LOBBY_MAX, TFT_MAX_ENTRANTS, TftFieldError, lobby_sizes

PER_LOBBY_MAX = 5
POINTS_LENGTH = LOBBY_MAX


def tft_lobby_sizes(stage, count: int) -> list[int]:
    """Lobby sizes for a concrete field, as ValidationErrors for the plan UI."""
    if type(count) is not int or not 6 <= count <= TFT_MAX_ENTRANTS:
        raise ValidationError(
            f"{stage.name} requires between 6 and {TFT_MAX_ENTRANTS} eligible entrants."
        )
    try:
        return lobby_sizes(count)
    except TftFieldError as error:
        raise ValidationError(
            f"{stage.name}: {count} entrants cannot be split into lobbies of at least 6."
        ) from error


def tft_outgoing_count(stage, incoming: int | None) -> int | None:
    if stage.tft_advancement_mode == Stage.TftAdvancementMode.PER_LOBBY:
        if incoming is None or stage.advancement_count is None:
            return None
        return -(-incoming // LOBBY_MAX) * stage.advancement_count
    return stage.advancement_count


def tft_points_warning(stage) -> str:
    """Flag a carried pool that mixes different points tables."""
    current = stage
    while current.tft_carry_points:
        previous = Stage.objects.filter(
            competition_id=current.competition_id, sequence=current.sequence - 1
        ).first()
        if previous is None or previous.format != Stage.Format.TFT:
            return ""
        if list(previous.tft_points) != list(stage.tft_points):
            return (
                "Carried points mix different points tables; "
                f"{previous.name} uses another table than {stage.name}."
            )
        current = previous
    return ""


def _validate_points(points) -> list[int]:
    if (
        not isinstance(points, (list, tuple))
        or len(points) != POINTS_LENGTH
        or any(type(p) is not int or p < 0 for p in points)
        or any(a < b for a, b in zip(points, points[1:]))
    ):
        raise ValidationError(
            "Points must be eight whole numbers, not negative and not increasing."
        )
    return list(points)


def _validate_rules(
    *,
    game_count,
    reseed_interval,
    placement_method,
    advancement_mode,
    advancement_count,
    tiebreak_preset,
):
    if type(game_count) is not int or not 1 <= game_count <= 20:
        raise ValidationError("Game count must be an integer between 1 and 20.")
    if reseed_interval is not None and (
        type(reseed_interval) is not int or not 1 <= reseed_interval < game_count
    ):
        raise ValidationError("Reseed interval must be fewer than the game count.")
    if placement_method not in Stage.TftPlacementMethod.values:
        raise ValidationError("Choose a supported placement method.")
    if tiebreak_preset not in Stage.TftTiebreakPreset.values:
        raise ValidationError("Choose a supported tiebreak preset.")
    if advancement_mode not in Stage.TftAdvancementMode.values + [""]:
        raise ValidationError("Choose a supported advancement mode.")
    if not advancement_mode:
        if advancement_count is not None:
            raise ValidationError("Choose an advancement mode for the quota.")
        return
    limit = (
        PER_LOBBY_MAX
        if advancement_mode == Stage.TftAdvancementMode.PER_LOBBY
        else TFT_MAX_ENTRANTS
    )
    if type(advancement_count) is not int or not 1 <= advancement_count <= limit:
        raise ValidationError(f"Advancement count must be between 1 and {limit}.")
    if advancement_mode == Stage.TftAdvancementMode.PER_LOBBY and reseed_interval:
        raise ValidationError("Per-lobby advancement cannot reseed between games.")


def configure_tft(
    *,
    actor,
    competition_id: int,
    expected_revision: int,
    stage_sequence: int = 1,
    name: str,
    game_count: int,
    reseed_interval: int | None,
    placement_method: str = Stage.TftPlacementMethod.SNAKE,
    points: Sequence[int] = (8, 7, 6, 5, 4, 3, 2, 1),
    advancement_mode: str = "",
    advancement_count: int | None = None,
    tiebreak_preset: str = Stage.TftTiebreakPreset.SIMPLE,
    carry_points: bool = False,
) -> Stage:
    require_organizer(actor, "competitions.change_competition")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        raise ValidationError({"name": "Enter a stage name of at most 100 characters."})
    points = _validate_points(points)
    _validate_rules(
        game_count=game_count,
        reseed_interval=reseed_interval,
        placement_method=placement_method,
        advancement_mode=advancement_mode,
        advancement_count=advancement_count,
        tiebreak_preset=tiebreak_preset,
    )
    if type(carry_points) is not bool:
        raise ValidationError("Carry points must be on or off.")
    with transaction.atomic():
        competition = _lock_competition(competition_id)
        _check_revision(competition, expected_revision)
        _validate_stage_sequence(competition, stage_sequence)
        if not competition.tournament_game.is_individual:
            raise ValidationError("TFT requires an individual division.")
        if carry_points:
            previous = competition.stages.filter(sequence=stage_sequence - 1).first()
            if previous is None or previous.format != Stage.Format.TFT:
                raise ValidationError("Carry points needs a preceding TFT stage.")
        stage = (
            Stage.objects.select_for_update()
            .filter(competition=competition, sequence=stage_sequence)
            .first()
        )
        values = dict(
            name=name.strip(),
            format=Stage.Format.TFT,
            series_mode=Stage.SeriesMode.FIXED_GAMES,
            default_series_length=game_count,
            grand_final_policy="",
            swiss_round_count=None,
            swiss_win_target=None,
            swiss_loss_limit=None,
            advancement_count=advancement_count,
            tft_game_count=game_count,
            tft_reseed_interval=reseed_interval,
            tft_placement_method=placement_method,
            tft_points=points,
            tft_advancement_mode=advancement_mode,
            tft_tiebreak_preset=tiebreak_preset,
            tft_carry_points=carry_points,
        )
        if stage:
            if stage.format != Stage.Format.TFT:
                stage.group_plans.all().delete()
            for key, value in values.items():
                setattr(stage, key, value)
            stage.save(update_fields=tuple(values))
        else:
            stage = Stage.objects.create(
                competition=competition, sequence=stage_sequence, **values
            )
        _invalidate_drafts(stage)
        _record_change(
            competition,
            actor=actor,
            kind="stage_configured",
            private_data={"stage_id": stage.pk, **values},
        )
        return stage
