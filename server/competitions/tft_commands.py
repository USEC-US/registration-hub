"""TFT stage setup inside the shared competition lock and revision boundary."""

import itertools
import secrets
from collections.abc import Mapping, Sequence

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone

from config.organizers import require_organizer
from registrations.models import Registration

from .command_support import (
    _check_revision,
    _lock_competition,
    _persist_stage_draw,
    _record_change,
    _stage_for_command,
    _validate_stage_sequence,
)
from .models import (
    CompetitionEntrant,
    GamePlacement,
    LobbyGame,
    LobbyRotation,
    LobbySeat,
    Stage,
    StageDraw,
)
from .stage_commands import _invalidate_drafts
from .tft import TFT_MAX_ENTRANTS, recorded_placement, standings_fingerprint
from .tft_corrections import (
    apply_tft_correction,
    apply_tft_move,
    preview_tft_correction,
    preview_tft_move,
    review_tft_correction,
)
from .tft_standings import (
    POINTS_LENGTH,
    TFT_WORKING_COUNTS,
    _build_rotation,
    _published_rotations,
    _seed_order,
    _validate_game_placements,
    tft_checkmate,
    tft_count_warning,
    tft_eligible_leader,
    tft_games_all_recorded,
    tft_lobby_sizes,
    tft_outgoing_count,
    tft_placements,
    tft_points_warning,
    tft_pool_draws,
    tft_qualification,
    tft_stage_finished,
    tft_standings,
    update_tft_completion,
)

__all__ = [
    "CHECKMATE_MAX",
    "PER_LOBBY_MAX",
    "POINTS_LENGTH",
    "TFT_WORKING_COUNTS",
    "apply_tft_correction",
    "apply_tft_move",
    "configure_tft",
    "generate_tft_rotation",
    "preview_tft_correction",
    "preview_tft_move",
    "publish_tft_rotation",
    "record_tft_game",
    "review_tft_correction",
    "save_tft_draw",
    "tft_checkmate",
    "tft_count_warning",
    "tft_eligible_leader",
    "tft_games_all_recorded",
    "tft_lobby_sizes",
    "tft_outgoing_count",
    "tft_placements",
    "tft_points_warning",
    "tft_pool_draws",
    "tft_qualification",
    "tft_stage_finished",
    "tft_standings",
    "tft_vacate_plan",
    "update_tft_completion",
    "vacate_tft_seats",
]

PER_LOBBY_MAX = 5
CHECKMATE_MAX = 1000


def _validate_points(points) -> list[int]:
    if (
        not isinstance(points, (list, tuple))
        or len(points) != POINTS_LENGTH
        or any(type(p) is not int or p < 0 for p in points)
        or any(a < b for a, b in itertools.pairwise(points))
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
    checkmate_threshold: int | None = None,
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
    if checkmate_threshold is not None:
        if (
            type(checkmate_threshold) is not int
            or not 1 <= checkmate_threshold <= CHECKMATE_MAX
        ):
            raise ValidationError(
                f"Checkmate threshold must be between 1 and {CHECKMATE_MAX} points."
            )
        if advancement_mode or reseed_interval is not None:
            raise ValidationError(
                "Checkmate is a final with one lobby: no advancement or re-seeding."
            )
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
        values = {
            "name": name.strip(),
            "format": Stage.Format.TFT,
            "series_mode": Stage.SeriesMode.FIXED_GAMES,
            "default_series_length": game_count,
            "grand_final_policy": "",
            "swiss_round_count": None,
            "swiss_win_target": None,
            "swiss_loss_limit": None,
            "advancement_count": advancement_count,
            "tft_game_count": game_count,
            "tft_reseed_interval": reseed_interval,
            "tft_placement_method": placement_method,
            "tft_points": points,
            "tft_advancement_mode": advancement_mode,
            "tft_tiebreak_preset": tiebreak_preset,
            "tft_carry_points": carry_points,
            "tft_checkmate_threshold": checkmate_threshold,
        }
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


def _persist_tft_fixtures(draw: StageDraw, entries: Sequence) -> LobbyRotation:
    return _build_rotation(
        draw, 1, [e.pk for e in sorted(entries, key=lambda e: e.seed)], ""
    )


def _tft_rotation_payload(rotation: LobbyRotation) -> dict:
    active = LobbySeat.objects.filter(vacated_at__isnull=True).select_related("entry")
    return {
        "rotation_id": rotation.pk,
        "number": rotation.number,
        "first_game": rotation.first_game,
        "last_game": rotation.last_game,
        "lobbies": [
            {
                "number": lobby.number,
                "entrant_ids": [seat.entry.entrant_id for seat in lobby.seats.all()],
            }
            for lobby in rotation.lobbies.prefetch_related(
                Prefetch("seats", queryset=active.order_by("seed"))
            )
        ],
    }


def save_tft_draw(
    *,
    actor,
    competition_id: int,
    expected_revision: int,
    stage_id: int | None = None,
) -> StageDraw:
    require_organizer(actor, "competitions.change_competition")
    with transaction.atomic():
        competition = _lock_competition(competition_id)
        _check_revision(competition, expected_revision)
        stage = _stage_for_command(competition, stage_id)
        if stage.format != Stage.Format.TFT or stage.sequence != 1:
            raise ValidationError(
                "Save first-stage TFT seeds; later draws use qualified handoffs."
            )
        if stage.published_at:
            raise ValidationError("The published draw cannot be replaced directly.")
        entrants = list(
            competition.entrants.select_for_update()
            .filter(is_selected=True, status=CompetitionEntrant.Status.ACTIVE)
            .order_by("pk")
        )
        ordered = [e.pk for e in entrants]
        if not 6 <= len(ordered) <= TFT_MAX_ENTRANTS:
            raise ValidationError(f"Choose between 6 and {TFT_MAX_ENTRANTS} entrants.")
        secrets.SystemRandom().shuffle(ordered)
        registrations = list(
            Registration.objects.select_for_update()
            .filter(pk__in=[e.registration_id for e in entrants])
            .order_by("pk")
        )
        if len(registrations) != len(ordered) or any(
            r.status != Registration.Status.APPROVED
            or r.tournament_game_id != competition.tournament_game_id
            for r in registrations
        ):
            raise ValidationError(
                "Every entrant must still be approved for this division."
            )
        draw = _persist_stage_draw(stage, ordered, randomized=True)
        _record_change(
            competition,
            actor=actor,
            kind="draw_saved",
            private_data={
                "draw_id": draw.pk,
                "entrant_order": ordered,
                "randomized": True,
                "tft_rotation": _tft_rotation_payload(draw.rotations.get()),
            },
        )
        return draw


def record_tft_game(
    *, actor, game_id: int, expected_revision: int, placements: Mapping[int, int]
) -> LobbyGame:
    require_organizer(actor, "competitions.change_competition")
    if type(game_id) is not int:
        raise ValidationError("Choose a game.")
    competition_id = (
        LobbyGame.objects.filter(pk=game_id)
        .values_list("lobby__rotation__draw__stage__competition_id", flat=True)
        .first()
    )
    if competition_id is None:
        raise ValidationError("Choose a game.")
    with transaction.atomic():
        competition = _lock_competition(competition_id)
        _check_revision(competition, expected_revision)
        game = (
            LobbyGame.objects.select_for_update()
            .select_related("lobby__rotation__draw__stage")
            .get(pk=game_id)
        )
        lobby, rotation = game.lobby, game.lobby.rotation
        if rotation.state != LobbyRotation.State.PUBLISHED:
            raise ValidationError(
                "Only games in the published rotation can be recorded."
            )
        if game.recorded_at:
            raise ValidationError("This game is already recorded.")
        if tft_checkmate(rotation.draw):
            raise ValidationError("Checkmate already decided this stage.")
        if (
            game.number > rotation.first_game
            and not lobby.games.filter(
                number=game.number - 1, recorded_at__isnull=False
            ).exists()
        ):
            raise ValidationError("Record the previous game in this lobby first.")
        seats = {
            s.pk: s
            for s in lobby.seats.filter(vacated_at__isnull=True).select_related("entry")
        }
        _validate_game_placements(placements, seats)
        GamePlacement.objects.bulk_create(
            GamePlacement(game=game, seat_id=seat_id, in_game_placement=place)
            for seat_id, place in placements.items()
        )
        game.recorded_at = timezone.now()
        game.save(update_fields=("recorded_at",))
        draw = rotation.draw
        update_tft_completion(draw)
        stage = draw.stage
        recorded = sorted(
            (recorded_placement(place, len(seats)), seats[seat_id].entry.entrant_id)
            for seat_id, place in placements.items()
        )
        _record_change(
            competition,
            actor=actor,
            kind="tft_game_recorded",
            private_data={"game_id": game.pk, "seat_placements": dict(placements)},
            public_data={
                "kind": "tft_game_recorded",
                "stage_id": stage.pk,
                "lobby_number": lobby.number,
                "game_number": game.number,
                "placements": [
                    {"entrant_id": entrant_id, "recorded": value}
                    for value, entrant_id in recorded
                ],
            },
        )
        return game


def generate_tft_rotation(
    *, actor, stage_id: int, expected_revision: int
) -> LobbyRotation:
    """Seed the next rotation from current standings; replaces an existing draft."""
    require_organizer(actor, "competitions.change_competition")
    competition_id = Stage.objects.values_list("competition_id", flat=True).get(
        pk=stage_id
    )
    with transaction.atomic():
        competition = _lock_competition(competition_id)
        _check_revision(competition, expected_revision)
        stage = _stage_for_command(competition, stage_id)
        draw = (
            stage.draws.select_for_update()
            .filter(state=StageDraw.State.PUBLISHED)
            .first()
        )
        if draw is None or stage.format != Stage.Format.TFT:
            raise ValidationError("Publish this TFT stage's draw first.")
        if stage.tft_reseed_interval is None:
            raise ValidationError("This TFT stage does not re-seed between games.")
        current = (
            _published_rotations(draw).select_for_update().order_by("-number").first()
        )
        if (
            current is None
            or LobbyGame.objects.filter(
                lobby__rotation=current, recorded_at__isnull=True
            ).exists()
        ):
            raise ValidationError("Record every game of the current rotation first.")
        if current.last_game >= stage.tft_game_count:
            raise ValidationError("Every game of this TFT stage is already scheduled.")
        standings = tft_standings(draw)
        seed_order = _seed_order(draw, standings)
        replaced = draw.rotations.filter(
            number=current.number + 1, state=LobbyRotation.State.DRAFT
        )
        regenerated = replaced.exists()
        replaced.update(state=LobbyRotation.State.SUPERSEDED)
        rotation = _build_rotation(
            draw, current.number + 1, seed_order, standings_fingerprint(standings)
        )
        payload = _tft_rotation_payload(rotation)
        _record_change(
            competition,
            actor=actor,
            kind="tft_rotation_saved",
            private_data={
                "stage_id": stage.pk,
                "draw_id": draw.pk,
                "regenerated": regenerated,
                "tft_rotation": payload,
            },
        )
        return rotation


def publish_tft_rotation(
    *, actor, rotation_id: int, expected_revision: int
) -> LobbyRotation:
    require_organizer(actor, "competitions.change_competition")
    competition_id = LobbyRotation.objects.values_list(
        "draw__stage__competition_id", flat=True
    ).get(pk=rotation_id)
    with transaction.atomic():
        competition = _lock_competition(competition_id)
        _check_revision(competition, expected_revision)
        rotation = (
            LobbyRotation.objects.select_for_update()
            .select_related("draw__stage")
            .get(pk=rotation_id)
        )
        draw = rotation.draw
        if (
            draw.state != StageDraw.State.PUBLISHED
            or rotation.state != LobbyRotation.State.DRAFT
            or rotation.number < 2
        ):
            raise ValidationError(
                "Choose a saved private re-seed of a current published TFT draw."
            )
        if rotation.source_fingerprint != standings_fingerprint(tft_standings(draw)):
            raise ValidationError(
                "Standings changed since this rotation was drawn; regenerate it."
            )
        from .qualification import entry_eligibility

        seated = list(
            draw.entries.filter(
                lobby_seats__rotation=rotation, lobby_seats__vacated_at__isnull=True
            ).select_related("entrant__registration")
        )
        if not all(entry_eligibility(seated).values()):
            raise ValidationError(
                "A seated entrant is no longer eligible; regenerate this rotation."
            )
        # A restore changes eligibility, not the standings fingerprint.
        eligible = entry_eligibility(
            list(draw.entries.select_related("entrant__registration"))
        )
        if {pk for pk, ok in eligible.items() if ok} != {e.pk for e in seated}:
            raise ValidationError(
                "An eligible entrant has no seat; regenerate this rotation."
            )
        rotation.state = LobbyRotation.State.PUBLISHED
        rotation.published_at = timezone.now()
        rotation.save(update_fields=("state", "published_at"))
        from .match_commands import _update_stage_completion

        _update_stage_completion(draw)
        _record_change(
            competition,
            actor=actor,
            kind="tft_rotation_published",
            private_data={"rotation_id": rotation.pk},
            public_data={
                "kind": "tft_rotation_published",
                "stage_id": draw.stage_id,
                **_tft_rotation_payload(rotation),
            },
        )
        return rotation


def tft_vacate_plan(entrant: CompetitionEntrant, draw: StageDraw | None = None):
    """Active seats to vacate and draft rotations to supersede for a removed entrant.

    Seats in fully played lobbies keep their history; draft re-seeds are regenerated.
    """
    seats = LobbySeat.objects.filter(
        entry__entrant=entrant,
        vacated_at__isnull=True,
        rotation__state=LobbyRotation.State.PUBLISHED,
        rotation__draw__state=StageDraw.State.PUBLISHED,
        lobby__games__recorded_at__isnull=True,
    ).distinct()
    drafts = LobbyRotation.objects.filter(
        state=LobbyRotation.State.DRAFT,
        draw__state=StageDraw.State.PUBLISHED,
        seats__entry__entrant=entrant,
        seats__vacated_at__isnull=True,
    ).distinct()
    if draw is not None:
        seats, drafts = seats.filter(rotation__draw=draw), drafts.filter(draw=draw)
    return seats, drafts


def vacate_tft_seats(
    entrant: CompetitionEntrant, now, draw: StageDraw | None = None
) -> list[int]:
    seats, drafts = tft_vacate_plan(entrant, draw)
    seat_ids = sorted(seats.values_list("pk", flat=True))
    LobbySeat.objects.filter(pk__in=seat_ids).update(vacated_at=now)
    LobbyRotation.objects.filter(pk__in=drafts.values("pk")).update(
        state=LobbyRotation.State.SUPERSEDED
    )
    return seat_ids
