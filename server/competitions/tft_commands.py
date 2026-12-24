"""TFT stage setup inside the shared competition lock and revision boundary."""

import hashlib
import itertools
import json
import secrets
from collections.abc import Mapping, Sequence

from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Prefetch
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
    Lobby,
    LobbyGame,
    LobbyRotation,
    LobbySeat,
    Stage,
    StageDraw,
)
from .stage_commands import _invalidate_drafts
from .tft import (
    LOBBY_MAX,
    TFT_MAX_ENTRANTS,
    TftFieldError,
    TftPlacement,
    TftStanding,
    checkmate_order,
    checkmate_winner,
    lobby_qualifiers,
    lobby_sizes,
    overall_qualifiers,
    place_seeds,
    rank_tft,
    recorded_placement,
    standings_fingerprint,
    targeted_move,
)

PER_LOBBY_MAX = 5
CHECKMATE_MAX = 1000
POINTS_LENGTH = LOBBY_MAX
TFT_CORRECTION_SALT = "competitions.tft_correction"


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


TFT_WORKING_COUNTS = (
    "Lobbies hold 6 to 8 players, so TFT works with 6 to 8, 12 to 16, "
    "or 18 or more players."
)


def tft_count_warning(competition) -> str:
    """Flag a player count that would otherwise only fail when seeding."""
    if not competition.stages.filter(
        sequence=1, format=Stage.Format.TFT, published_at__isnull=True
    ).exists():
        return ""
    count = competition.entrants.filter(
        is_selected=True, status=CompetitionEntrant.Status.ACTIVE
    ).count()
    if not count:
        return ""
    try:
        lobby_sizes(count)
    except TftFieldError:
        return (
            f"{count} players cannot be split into lobbies of 6 to 8. "
            f"{TFT_WORKING_COUNTS}"
        )
    return ""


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


def _build_rotation(
    draw: StageDraw, number: int, seed_order: list[int], fingerprint: str
) -> LobbyRotation:
    """Create a DRAFT rotation; seed_order is StageEntry ids, best seed first."""
    stage = draw.stage
    previous = (
        draw.rotations.filter(number=number - 1)
        .exclude(state=LobbyRotation.State.SUPERSEDED)
        .first()
    )
    first_game = previous.last_game + 1 if previous else 1
    last_game = min(
        first_game + (stage.tft_reseed_interval or stage.tft_game_count) - 1,
        stage.tft_game_count,
    )
    version = (
        draw.rotations.filter(number=number).aggregate(v=Max("version"))["v"] or 0
    ) + 1
    rotation = LobbyRotation.objects.create(
        draw=draw,
        number=number,
        first_game=first_game,
        last_game=last_game,
        version=version,
        placement_method=stage.tft_placement_method,
        source_fingerprint=fingerprint,
    )
    seeds = {entry_id: seed for seed, entry_id in enumerate(seed_order, 1)}
    groups = place_seeds(seed_order, stage.tft_placement_method)
    lobbies = Lobby.objects.bulk_create(
        Lobby(rotation=rotation, number=n, size_at_generation=len(group))
        for n, group in enumerate(groups, 1)
    )
    LobbySeat.objects.bulk_create(
        LobbySeat(
            lobby=lobby, rotation=rotation, entry_id=entry_id, seed=seeds[entry_id]
        )
        for lobby, group in zip(lobbies, groups, strict=True)
        for entry_id in group
    )
    LobbyGame.objects.bulk_create(
        LobbyGame(lobby=lobby, number=game)
        for lobby in lobbies
        for game in range(first_game, last_game + 1)
    )
    return rotation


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


def _published_rotations(draw: StageDraw):
    return draw.rotations.filter(state=LobbyRotation.State.PUBLISHED)


def tft_pool_draws(draw: StageDraw) -> list[StageDraw]:
    pool = [draw]
    while pool[0].stage.tft_carry_points and pool[0].source_draw_id:
        pool.insert(0, pool[0].source_draw)
    return pool


def tft_placements(
    draw: StageDraw,
    *,
    overrides: Mapping[int, Mapping[int, int]] | None = None,
    before_game: int | None = None,
) -> tuple[list[TftPlacement], list[tuple[int, int]]]:
    """before_game limits this draw's own games (carried pool games all count)."""
    entry_ids = {e.entrant_id: e.pk for e in draw.entries.all()}
    placements: list[TftPlacement] = []
    pool_games: list[tuple[int, int]] = []
    for pool_draw in tft_pool_draws(draw):
        stage = pool_draw.stage
        pool_games += [(stage.sequence, n) for n in range(1, stage.tft_game_count + 1)]
        games: dict[int, list] = {}
        for row in GamePlacement.objects.filter(
            game__lobby__rotation__in=_published_rotations(pool_draw)
        ).select_related("seat__entry", "game"):
            games.setdefault(row.game_id, []).append(row)
        for game_id, rows in games.items():
            if (
                before_game is not None
                and pool_draw.pk == draw.pk
                and rows[0].game.number >= before_game
            ):
                continue
            given = (overrides or {}).get(game_id, {})
            for row in rows:
                entry_id = entry_ids.get(row.seat.entry.entrant_id)
                if entry_id is None:
                    continue
                recorded = recorded_placement(
                    given.get(row.seat_id, row.in_game_placement), len(rows)
                )
                placements.append(
                    TftPlacement(
                        stage.sequence,
                        row.game.number,
                        entry_id,
                        recorded,
                        stage.tft_points[recorded - 1],
                        pool_draw.pk != draw.pk,
                    )
                )
    return placements, pool_games


def tft_standings(
    draw: StageDraw,
    *,
    overrides: Mapping[int, Mapping[int, int]] | None = None,
    before_game: int | None = None,
) -> list[TftStanding]:
    seeds = {e.pk: e.seed for e in draw.entries.all()}
    rotations = _published_rotations(draw)
    if before_game is not None:
        rotations = rotations.filter(first_game__lt=before_game)
    latest = rotations.order_by("-number").first()
    if latest:
        seeds.update(
            LobbySeat.objects.filter(rotation=latest, vacated_at__isnull=True)
            .values_list("entry_id", "seed")
            .iterator()
        )
    placements, pool_games = tft_placements(
        draw, overrides=overrides, before_game=before_game
    )
    standings = rank_tft(
        seeds, placements, pool_games, preset=draw.stage.tft_tiebreak_preset
    )
    found = tft_checkmate(draw, overrides=overrides, placements=placements)
    return checkmate_order(standings, found[0]) if found else standings


def tft_checkmate(
    draw: StageDraw,
    *,
    overrides: Mapping[int, Mapping[int, int]] | None = None,
    placements: Sequence[TftPlacement] | None = None,
) -> tuple[int, int] | None:
    """(entry_id, game_number) of the Checkmate win, or None (also when Checkmate is off)."""
    threshold = draw.stage.tft_checkmate_threshold
    if threshold is None:
        return None
    from .qualification import entry_eligibility

    if placements is None:
        placements, _ = tft_placements(draw, overrides=overrides)
    winners = {}
    for game_id, number, seat_id, entry_id, place in GamePlacement.objects.filter(
        game__lobby__rotation__in=_published_rotations(draw)
    ).values_list(
        "game_id", "game__number", "seat_id", "seat__entry_id", "in_game_placement"
    ):
        if (overrides or {}).get(game_id, {}).get(seat_id, place) == 1:
            winners[number] = entry_id
    eligibility = entry_eligibility(
        list(draw.entries.select_related("entrant__registration"))
    )
    eligible = {pk for pk, ok in eligibility.items() if ok}
    return checkmate_winner(placements, winners, threshold, eligible)


def tft_games_all_recorded(draw: StageDraw) -> bool:
    rotations = list(_published_rotations(draw))
    covered = {g for r in rotations for g in range(r.first_game, r.last_game + 1)}
    return covered == set(range(1, draw.stage.tft_game_count + 1)) and not (
        LobbyGame.objects.filter(
            lobby__rotation__in=rotations, recorded_at__isnull=True
        ).exists()
    )


def tft_stage_finished(
    draw: StageDraw, *, overrides: Mapping[int, Mapping[int, int]] | None = None
) -> bool:
    """Every game recorded, or a Checkmate already decided the stage."""
    return (
        tft_games_all_recorded(draw)
        or tft_checkmate(draw, overrides=overrides) is not None
    )


def tft_eligible_leader(
    draw: StageDraw, *, overrides: Mapping[int, Mapping[int, int]] | None = None
) -> int | None:
    """Entrant id of the first standing that is still eligible (see entry_eligibility)."""
    from .qualification import entry_eligibility

    entries = list(draw.entries.select_related("entrant__registration"))
    eligible = entry_eligibility(entries)
    by_entry = {e.pk: e.entrant_id for e in entries}
    return next(
        (
            by_entry[s.entry_id]
            for s in tft_standings(draw, overrides=overrides)
            if eligible[s.entry_id]
        ),
        None,
    )


def tft_qualification(
    draw: StageDraw,
    *,
    entrant_statuses: Mapping[int, str] | None = None,
    overrides: Mapping[int, Mapping[int, int]] | None = None,
    standings: Sequence[TftStanding] | None = None,
) -> dict:
    """Same snapshot shape as stage_qualification; qualifiers are in handoff order."""
    from .qualification import entry_eligibility

    stage = draw.stage
    entries = list(draw.entries.select_related("entrant__registration"))
    eligibility = entry_eligibility(entries, entrant_statuses=entrant_statuses)
    eligible = {pk for pk, ok in eligibility.items() if ok}
    if standings is None:
        standings = tft_standings(draw, overrides=overrides)
    complete = tft_games_all_recorded(draw)
    qualifiers: list[int] = []
    if complete and stage.tft_advancement_mode == Stage.TftAdvancementMode.OVERALL:
        qualifiers = overall_qualifiers(standings, stage.advancement_count, eligible)
    elif complete and stage.tft_advancement_mode == Stage.TftAdvancementMode.PER_LOBBY:
        rotation = _published_rotations(draw).get()
        by_lobby: dict[int, list[int]] = {
            lobby_id: [] for lobby_id in rotation.lobbies.values_list("pk", flat=True)
        }
        for lobby_id, entry_id in LobbySeat.objects.filter(
            rotation=rotation, vacated_at__isnull=True
        ).values_list("lobby_id", "entry_id"):
            by_lobby[lobby_id].append(entry_id)
        lobbies = list(by_lobby.values())
        qualifiers = lobby_qualifiers(
            standings, lobbies, stage.advancement_count, eligible
        )
    fingerprint = hashlib.sha256(
        json.dumps(
            [standings_fingerprint(standings), sorted(eligibility.items())]
        ).encode()
    ).hexdigest()
    return {
        "qualification_state": "RESOLVED" if complete else "PENDING",
        "earned_qualifier_entry_ids": qualifiers,
        "earned_resolution_ids": [],
        "qualifier_entry_ids": qualifiers,
        "fingerprint": fingerprint,
        "block_reason": None,
        "bands": [],
        "cutoffs": [],
        "resolution_states": {},
    }


def update_tft_completion(draw: StageDraw) -> None:
    stage = draw.stage
    final = not stage.competition.stages.filter(sequence__gt=stage.sequence).exists()
    stage.champion_id = None
    stage.completed_without_champion = False
    stage.completed_at = None
    if tft_stage_finished(draw):
        stage.status = Stage.Status.COMPLETE
        stage.completed_at = timezone.now()
        if final:
            stage.champion_id = tft_eligible_leader(draw)
            stage.completed_without_champion = stage.champion_id is None
    else:
        started = LobbyGame.objects.filter(
            lobby__rotation__in=_published_rotations(draw), recorded_at__isnull=False
        ).exists()
        stage.status = Stage.Status.IN_PROGRESS if started else Stage.Status.READY
    stage.save(
        update_fields=(
            "status",
            "champion",
            "completed_without_champion",
            "completed_at",
        )
    )


def _validate_game_placements(placements, seat_ids) -> None:
    if (
        not isinstance(placements, Mapping)
        or set(placements) != set(seat_ids)
        or any(type(v) is not int for v in placements.values())
        or sorted(placements.values()) != list(range(1, len(seat_ids) + 1))
    ):
        raise ValidationError(
            f"Place every seated player exactly once, 1 to {len(seat_ids)}."
        )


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


def _seed_order(draw: StageDraw, standings: Sequence[TftStanding]) -> list[int]:
    """Eligible entries in standings order; refuses a field that cannot be split."""
    from .qualification import entry_eligibility

    eligible = entry_eligibility(
        list(draw.entries.select_related("entrant__registration"))
    )
    order = [s.entry_id for s in standings if eligible[s.entry_id]]
    tft_lobby_sizes(draw.stage, len(order))
    return order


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
        from .commands import _update_stage_completion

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


def _move_candidate(lobby: Lobby) -> dict | None:
    """The offered move into this lobby, or None; the caller holds the competition lock."""
    rotation = lobby.rotation
    if (
        rotation.state != LobbyRotation.State.PUBLISHED
        or rotation.draw.state != StageDraw.State.PUBLISHED
    ):
        return None
    lobbies, next_game = {}, {}
    for other in rotation.lobbies.all():
        lobbies[other.number] = list(
            other.seats.filter(vacated_at__isnull=True).values_list("entry_id", "seed")
        )
        next_game[other.number] = (
            other.games.filter(recorded_at__isnull=True)
            .order_by("number")
            .values_list("number", flat=True)
            .first()
        )
    move = targeted_move(lobbies)
    if move is None or move[2] != lobby.number:
        return None
    entry_id, source, target = move
    # Both lobbies must still be on the rotation's earliest unrecorded game.
    pending = [n for n in next_game.values() if n is not None]
    if not pending or not next_game[source] == next_game[target] == min(pending):
        return None
    seed = next(s for e, s in lobbies[source] if e == entry_id)
    return {
        "entry_id": entry_id,
        "entrant_id": rotation.draw.entries.get(pk=entry_id).entrant_id,
        "from_lobby": source,
        "to_lobby": target,
        "seed": seed,
    }


def _public_move(candidate: dict | None) -> dict | None:
    return candidate and {k: v for k, v in candidate.items() if k != "entry_id"}


def preview_tft_move(*, actor, lobby_id: int, expected_revision: int) -> dict | None:
    """Offer to move the largest lobby's lowest-seeded player into this short lobby."""
    require_organizer(actor, "competitions.change_competition")
    lobby = (
        Lobby.objects.select_related("rotation__draw")
        .filter(pk=lobby_id if type(lobby_id) is int else None)
        .first()
    )
    if lobby is None:
        raise ValidationError("Choose a lobby.")
    _check_revision(lobby.rotation.draw.stage.competition, expected_revision)
    return _public_move(_move_candidate(lobby))


def apply_tft_move(
    *, actor, lobby_id: int, expected_revision: int, internal_reason: str = ""
) -> LobbySeat:
    require_organizer(actor, "competitions.change_competition")
    competition_id = (
        Lobby.objects.filter(pk=lobby_id if type(lobby_id) is int else None)
        .values_list("rotation__draw__stage__competition_id", flat=True)
        .first()
    )
    if competition_id is None:
        raise ValidationError("Choose a lobby.")
    with transaction.atomic():
        competition = _lock_competition(competition_id)
        _check_revision(competition, expected_revision)
        lobby = Lobby.objects.select_related("rotation__draw").get(pk=lobby_id)
        candidate = _move_candidate(lobby)
        if candidate is None:
            raise ValidationError("No move is available for this lobby.")
        old = LobbySeat.objects.select_for_update().get(
            lobby__rotation=lobby.rotation,
            lobby__number=candidate["from_lobby"],
            entry_id=candidate["entry_id"],
            vacated_at__isnull=True,
        )
        old.vacated_at = timezone.now()
        old.save(update_fields=("vacated_at",))
        seat = LobbySeat.objects.create(
            lobby=lobby,
            rotation=lobby.rotation,
            entry_id=old.entry_id,
            seed=old.seed,
            moved_from=old,
        )
        _record_change(
            competition,
            actor=actor,
            kind="tft_seat_moved",
            internal_reason=internal_reason,
            private_data={
                k: candidate[k]
                for k in ("entrant_id", "from_lobby", "to_lobby", "seed")
            },
            public_data={
                "kind": "tft_seat_moved",
                "stage_id": lobby.rotation.draw.stage_id,
                "from_lobby": candidate["from_lobby"],
                "to_lobby": candidate["to_lobby"],
            },
        )
        return seat


def _standing_rows(draw: StageDraw, standings: Sequence[TftStanding]) -> dict:
    entrants = {e.pk: e.entrant_id for e in draw.entries.all()}
    return {
        entrants[s.entry_id]: {"rank": s.rank, "points": s.points} for s in standings
    }


def _tft_correction_payload(
    game: LobbyGame, *, competition_revision: int, placements
) -> dict:
    """Signed preview payload; the impact walks the corrected draw and its carried chain."""
    from .handoff_commands import project_handoff_corrections

    rotation = game.lobby.rotation
    draw = rotation.draw
    if (
        draw.state != StageDraw.State.PUBLISHED
        or rotation.state != LobbyRotation.State.PUBLISHED
        or game.recorded_at is None
    ):
        raise ValidationError(
            "Only a recorded game of a current published rotation can be corrected."
        )
    recorded = dict(game.placements.values_list("seat_id", "in_game_placement"))
    _validate_game_placements(placements, set(recorded))
    if dict(placements) == recorded:
        raise ValidationError("Nothing to correct.")
    overrides = {game.pk: dict(placements)}
    qualification = tft_qualification(draw, overrides=overrides)
    handoff = project_handoff_corrections(
        draw,
        projected_qualification=qualification,
        source_needs_replay=False,
        tft_overrides=overrides,
    )
    retired = set(handoff["superseded_draw_ids"])
    chain = [draw]
    while successor := (
        StageDraw.objects.filter(
            source_draw=chain[-1],
            state=StageDraw.State.PUBLISHED,
            stage__tft_carry_points=True,
        )
        .exclude(pk__in=retired)
        .first()
    ):
        chain.append(successor)
    standings_changed, superseded, republish = [], [], []
    qualification_changed = False
    for current in chain:
        before = _standing_rows(current, tft_standings(current))
        after = _standing_rows(current, tft_standings(current, overrides=overrides))
        standings_changed += [
            {
                "stage_id": current.stage_id,
                "entrant_id": entrant_id,
                "before": before[entrant_id],
                "after": after[entrant_id],
            }
            for entrant_id in sorted(after)
            if before[entrant_id] != after[entrant_id]
        ]
        qualification_changed |= (
            tft_qualification(current)["qualifier_entry_ids"]
            != tft_qualification(current, overrides=overrides)["qualifier_entry_ids"]
        )
        # Rotation 1 holds handoff seeds; the handoff projection covers it.
        later = (
            current.rotations.exclude(state=LobbyRotation.State.SUPERSEDED)
            .filter(number__gt=rotation.number if current == draw else 1)
            .order_by("number")
        )
        for candidate in later:
            if LobbyGame.objects.filter(
                lobby__rotation=candidate, recorded_at__isnull=False
            ).exists():
                continue
            standings = tft_standings(
                current, overrides=overrides, before_game=candidate.first_game
            )
            if candidate.source_fingerprint != standings_fingerprint(standings):
                try:
                    _seed_order(current, standings)
                except ValidationError:
                    # shortcut: an unsplittable field keeps the old rotation unflagged; surface it in the impact if organizers need to see it.
                    continue
                superseded.append(candidate.pk)
                if candidate.state == LobbyRotation.State.PUBLISHED:
                    republish.append(candidate.pk)
    final_stage = draw.stage.competition.stages.order_by("-sequence").first()
    final_draw = final_stage.draws.filter(state=StageDraw.State.PUBLISHED).first()
    champion_before = champion_after = final_stage.champion_id
    if final_draw and final_draw.pk in retired:
        champion_after = None
    elif final_draw in chain:
        champion_after = (
            tft_eligible_leader(final_draw, overrides=overrides)
            if tft_stage_finished(final_draw, overrides=overrides)
            else None
        )
    return {
        "competition_id": draw.stage.competition_id,
        "revision": competition_revision,
        "game_id": game.pk,
        "placements": sorted([seat, place] for seat, place in placements.items()),
        "draw_ids": [d.pk for d in chain],
        "impact": {
            "standings_changed": standings_changed,
            "superseded_rotations": superseded,
            "published_rotations_to_republish": republish,
            "qualification_changed": qualification_changed,
            "champion_before": champion_before,
            "champion_after": champion_after,
            "handoff": handoff
            if handoff["retained_draw_ids"] or handoff["superseded_draw_ids"]
            else None,
        },
    }


def _correction_game(game_id) -> LobbyGame:
    game = (
        LobbyGame.objects.select_related("lobby__rotation__draw__stage__competition")
        .filter(pk=game_id if type(game_id) is int else None)
        .first()
    )
    if game is None:
        raise ValidationError("Choose a game.")
    return game


def _load_tft_correction_token(token: str) -> dict:
    try:
        return signing.loads(token, salt=TFT_CORRECTION_SALT, max_age=3600)
    except signing.BadSignature as error:
        raise ValidationError(
            "The correction preview is invalid or expired."
        ) from error


def _recheck_tft_correction(game: LobbyGame, submitted: dict, revision: int) -> dict:
    current = _tft_correction_payload(
        game, competition_revision=revision, placements=dict(submitted["placements"])
    )
    if current != submitted:
        raise ValidationError("The correction impact changed. Preview it again.")
    return current


def preview_tft_correction(
    *, actor, game_id: int, expected_revision: int, placements: Mapping[int, int]
) -> dict:
    require_organizer(actor, "competitions.change_competition")
    game = _correction_game(game_id)
    competition = game.lobby.rotation.draw.stage.competition
    _check_revision(competition, expected_revision)
    payload = _tft_correction_payload(
        game, competition_revision=competition.revision, placements=placements
    )
    return {
        "token": signing.dumps(payload, salt=TFT_CORRECTION_SALT, compress=True),
        "impact": payload["impact"],
    }


def review_tft_correction(
    *,
    actor,
    token: str,
    expected_game_id: int | None = None,
    expected_competition_id: int | None = None,
) -> dict:
    require_organizer(actor, "competitions.change_competition")
    submitted = _load_tft_correction_token(token)
    if (expected_game_id is not None and submitted["game_id"] != expected_game_id) or (
        expected_competition_id is not None
        and submitted["competition_id"] != expected_competition_id
    ):
        raise ValidationError("This correction preview belongs to a different game.")
    game = _correction_game(submitted["game_id"])
    competition = game.lobby.rotation.draw.stage.competition
    _check_revision(competition, submitted["revision"])
    current = _recheck_tft_correction(game, submitted, competition.revision)
    return {"token": token, "impact": current["impact"]}


def apply_tft_correction(
    *,
    actor,
    token: str,
    internal_reason: str,
    expected_game_id: int | None = None,
    expected_competition_id: int | None = None,
) -> LobbyGame:
    require_organizer(actor, "competitions.change_competition")
    if not isinstance(internal_reason, str) or not internal_reason.strip():
        raise ValidationError("An internal correction reason is required.")
    submitted = _load_tft_correction_token(token)
    if (expected_game_id is not None and submitted["game_id"] != expected_game_id) or (
        expected_competition_id is not None
        and submitted["competition_id"] != expected_competition_id
    ):
        raise ValidationError("This correction preview belongs to a different game.")
    from .commands import _update_stage_completion
    from .handoff_commands import apply_handoff_impact, public_handoff_impact

    with transaction.atomic():
        competition = _lock_competition(submitted["competition_id"])
        _check_revision(competition, submitted["revision"])
        game = (
            LobbyGame.objects.select_for_update()
            .select_related("lobby__rotation__draw__stage")
            .get(pk=submitted["game_id"])
        )
        current = _recheck_tft_correction(game, submitted, competition.revision)
        impact = current["impact"]
        after = dict(submitted["placements"])
        before = dict(game.placements.values_list("seat_id", "in_game_placement"))
        game.placements.all().delete()
        GamePlacement.objects.bulk_create(
            GamePlacement(game=game, seat_id=seat_id, in_game_placement=place)
            for seat_id, place in after.items()
        )
        for old in (
            LobbyRotation.objects.filter(pk__in=impact["superseded_rotations"])
            .select_related("draw__stage")
            .order_by("draw__stage__sequence", "number")
        ):
            was_published = old.state == LobbyRotation.State.PUBLISHED
            old.state = LobbyRotation.State.SUPERSEDED
            old.save(update_fields=("state",))
            standings = tft_standings(old.draw, before_game=old.first_game)
            rotation = _build_rotation(
                old.draw,
                old.number,
                _seed_order(old.draw, standings),
                standings_fingerprint(standings),
            )
            if was_published:
                rotation.state = LobbyRotation.State.PUBLISHED
                rotation.published_at = timezone.now()
                rotation.save(update_fields=("state", "published_at"))
        if impact["handoff"]:
            apply_handoff_impact(impact["handoff"])
        for draw in StageDraw.objects.filter(pk__in=current["draw_ids"]):
            _update_stage_completion(draw)
        _record_change(
            competition,
            actor=actor,
            kind="tft_game_corrected",
            internal_reason=internal_reason,
            private_data={
                "game_id": game.pk,
                "before": before,
                "after": after,
                "impact": impact,
            },
            public_data={
                "kind": "tft_game_corrected",
                "stage_id": game.lobby.rotation.draw.stage_id,
                "lobby_number": game.lobby.number,
                "game_number": game.number,
                **(
                    {"handoff_impact": public_handoff_impact(impact["handoff"])}
                    if impact["handoff"]
                    else {}
                ),
            },
        )
        return game
