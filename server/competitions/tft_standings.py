import hashlib
import json
from collections.abc import Mapping, Sequence

from django.core.exceptions import ValidationError
from django.db.models import Max
from django.utils import timezone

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
)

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


def _seed_order(draw: StageDraw, standings: Sequence[TftStanding]) -> list[int]:
    """Eligible entries in standings order; refuses a field that cannot be split."""
    from .qualification import entry_eligibility

    eligible = entry_eligibility(
        list(draw.entries.select_related("entrant__registration"))
    )
    order = [s.entry_id for s in standings if eligible[s.entry_id]]
    tft_lobby_sizes(draw.stage, len(order))
    return order
