"""Match-day Results tab: rows that can be recorded now, and recorded results."""

from django.core.exceptions import ValidationError
from django.db.models import Max, Prefetch
from django.urls import reverse

from .admin_workspace import (
    match_card,
    recordable,
    round_label,
    series_label,
    slot_label,
)
from .commands import finalize_match
from .tft_commands import record_tft_game
from .models import (
    Competition,
    GamePlacement,
    Lobby,
    LobbyGame,
    LobbyRotation,
    LobbySeat,
    Match,
    MatchSlot,
    Round,
    Stage,
    StageDraw,
)

NOTHING_WAITING = (
    "No results are waiting. The next step is on the Bracket & matches tab."
)
CHECKMATE_NOTE = "Checkmate decided this stage."
SECTION_ORDER = {section: index for index, section in enumerate(Round.Section)}


def _matches(draw):
    return _matches_for(Match.objects.filter(round__draw=draw))


def _ended(draw):
    return draw.stage.competition.ended_at is not None


def _recordable_matches(draw):
    if draw.state != StageDraw.State.PUBLISHED:
        return []
    matches = [m for m in _matches(draw) if recordable(m)]
    return sorted(
        matches,
        key=lambda m: (SECTION_ORDER[m.round.section], m.round.number, m.number),
    )


def ready_match_ids(draw) -> set[int]:
    return {match.pk for match in _recordable_matches(draw)}


def match_rows(draw, user, *, only=None) -> list[dict]:
    matches = [m for m in _recordable_matches(draw) if only is None or m.pk in only]
    if not matches:
        return []
    last = dict(draw.rounds.values_list("section").annotate(last=Max("number")))
    editable = user.has_perm("competitions.change_match") and not _ended(draw)
    rows = []
    for match in matches:
        card = match_card(match, user)
        slots = sorted(match.slots.all(), key=lambda slot: slot.position)
        rows.append(
            {
                "id": match.pk,
                "code": match.code,
                "short_code": card["short_code"],
                "round_label": round_label(
                    match.round, last_round_number=last[match.round.section]
                ),
                "group_name": match.round.group.name if match.round.group_id else None,
                "series_label": card["series_label"],
                "series_length": card["series_length"],
                "sides": [
                    {
                        "position": slot.position,
                        "label": side["label"],
                        "entry_id": slot.resolved_entry_id,
                    }
                    for slot, side in zip(
                        slots,
                        sorted(card["slots"], key=lambda item: item["position"]),
                        strict=True,
                    )
                ],
                "editable": editable,
                "save_url": reverse(
                    "admin:competitions_results_match_save",
                    args=[draw.stage.competition_id, match.pk],
                )
                if editable
                else None,
            }
        )
    return rows


def _rotations(draw):
    seats = LobbySeat.objects.select_related("entry__entrant")
    games = LobbyGame.objects.prefetch_related(
        Prefetch("placements", GamePlacement.objects.select_related("seat"))
    )
    return draw.rotations.exclude(
        state=LobbyRotation.State.SUPERSEDED
    ).prefetch_related(
        Prefetch(
            "lobbies",
            Lobby.objects.prefetch_related(
                Prefetch("seats", seats), Prefetch("games", games)
            ),
        )
    )


def _ready_games(draw):
    """Mirror of tft_workspace's record_url rule, as (lobby, game) pairs."""
    from .tft_commands import tft_checkmate

    if draw.state != StageDraw.State.PUBLISHED or _ended(draw) or tft_checkmate(draw):
        return []
    ready = []
    for rotation in _rotations(draw):
        if rotation.state != LobbyRotation.State.PUBLISHED:
            continue
        for lobby in rotation.lobbies.all():
            previous_recorded = True
            for game in lobby.games.all():
                if game.recorded_at is None and previous_recorded:
                    ready.append((lobby, game))
                previous_recorded = game.recorded_at is not None
    return ready


def ready_game_ids(draw) -> set[int]:
    return {game.pk for _, game in _ready_games(draw)}


def tft_blocks(draw, user, *, only=None) -> list[dict]:
    editable = user.has_perm("competitions.change_competition") and not _ended(draw)
    blocks = []
    for lobby, game in _ready_games(draw):
        if only is not None and game.pk not in only:
            continue
        seats = [seat for seat in lobby.seats.all() if seat.vacated_at is None]
        blocks.append(
            {
                "game_id": game.pk,
                "lobby_number": lobby.number,
                "game_number": game.number,
                "seats": [
                    {
                        "id": seat.pk,
                        "seed": seat.seed,
                        "name": seat.entry.entrant.display_name,
                    }
                    for seat in seats
                ],
                "seat_ids": ",".join(str(seat.pk) for seat in seats),
                "shift": 8 - len(seats),
                "editable": editable,
                "save_url": reverse(
                    "admin:competitions_results_tft_save",
                    args=[draw.stage.competition_id, game.pk],
                )
                if editable
                else None,
            }
        )
    return blocks


def _match_label(card, match):
    one, two = sorted(card["slots"], key=lambda item: item["position"])
    if match.outcome == Match.Outcome.DOUBLE_FORFEIT:
        return f"{card['title']} · Double forfeit"
    return f"{one['label']} {one['score']}–{two['score']} {two['label']}"


def _game_label(lobby, game):
    from .tft import recorded_placement

    seats = {seat.pk: seat for seat in lobby.seats.all()}
    rows = list(game.placements.all())
    places = sorted(
        (
            recorded_placement(row.in_game_placement, len(rows)),
            seats[row.seat_id].entry.entrant.display_name,
        )
        for row in rows
    )
    return f"Lobby {lobby.number} · Game {game.number}: " + ", ".join(
        f"{place}. {name}" for place, name in places
    )


def recorded_match_row(match, user) -> dict:
    card = match_card(match, user)
    return {
        "kind": "match",
        "label": _match_label(card, match),
        "correct_url": card["result_url"]
        if card["result_label"] == "Correct result"
        else None,
        "at": match.completed_at,
    }


def recorded_rows(draw, user) -> list[dict]:
    rows = [
        recorded_match_row(match, user)
        for match in _matches(draw)
        .filter(status=Match.Status.FINAL)
        .exclude(outcome__in=(Match.Outcome.BYE, Match.Outcome.EMPTY))
        .exclude(round__state=Round.State.SUPERSEDED)
    ]
    can_correct = (
        user.has_perm("competitions.change_competition")
        and not _ended(draw)
        and draw.state == StageDraw.State.PUBLISHED
    )
    for rotation in _rotations(draw):
        for lobby in rotation.lobbies.all():
            for game in lobby.games.all():
                if game.recorded_at is None:
                    continue
                rows.append(
                    {
                        "kind": "tft",
                        "game_id": game.pk,
                        "label": _game_label(lobby, game),
                        "correct_url": reverse(
                            "admin:competitions_tft_game_correct",
                            args=[draw.stage.competition_id, game.pk],
                        )
                        if can_correct
                        and rotation.state == LobbyRotation.State.PUBLISHED
                        else None,
                        "at": game.recorded_at,
                    }
                )
    return sorted(rows, key=lambda row: row["at"], reverse=True)


def results_note(draw, *, waiting: bool) -> str | None:
    from .tft_commands import tft_checkmate

    if waiting:
        return None
    if draw.stage.format == Stage.Format.TFT and tft_checkmate(draw):
        return CHECKMATE_NOTE
    return NOTHING_WAITING


def results_context(competition, stage, draw, user) -> dict:
    if stage.format == Stage.Format.TFT:
        matches, lobbies = [], tft_blocks(draw, user)
    else:
        matches, lobbies = match_rows(draw, user), []
    return {
        "result_matches": matches,
        "result_lobbies": lobbies,
        "result_recorded": recorded_rows(draw, user),
        "results_note": results_note(draw, waiting=bool(matches or lobbies)),
    }


class RowChanged(ValidationError):
    """What the row showed is no longer true; the organizer must look again."""


def load_match(match_id: int) -> Match:
    return _matches_for(Match.objects.filter(pk=match_id)).get()


def _matches_for(queryset):
    slots = MatchSlot.objects.select_related(
        "entry__entrant", "resolved_entry__entrant", "source_match"
    )
    return queryset.select_related(
        "round__draw__stage__competition", "round__group", "round__tie_resolution"
    ).prefetch_related(Prefetch("slots", queryset=slots))


def _guard_match(match, actor, entry_ids, series_length):
    if match.status == Match.Status.FINAL:
        label = recorded_match_row(match, actor)["label"]
        raise RowChanged(f"This match was already recorded: {label}.")
    slots = sorted(match.slots.all(), key=lambda slot: slot.position)
    if tuple(slot.resolved_entry_id for slot in slots) != tuple(entry_ids):
        names = " vs ".join(slot_label(slot) for slot in slots)
        raise RowChanged(f"This match is now {names}. Check the result and save again.")
    if match.effective_series_length != series_length:
        rule = series_label(match.effective_series_mode, match.effective_series_length)
        raise RowChanged(f"This match is now {rule}. Check the result and save again.")


def check_match_row(*, actor, match_id: int, entry_ids, series_length: int) -> Match:
    match = load_match(match_id)
    _guard_match(match, actor, entry_ids, series_length)
    return match


def record_match_row(
    *,
    actor,
    match_id: int,
    entry_ids: tuple[int, int],
    series_length: int,
    outcome: str,
    side_one_score: int | None,
    side_two_score: int | None,
    winner_position: int | None,
) -> Match:
    """Record against the current revision once the row's pairing still holds."""
    for attempt in range(2):
        match = check_match_row(
            actor=actor,
            match_id=match_id,
            entry_ids=entry_ids,
            series_length=series_length,
        )
        competition = match.round.draw.stage.competition
        try:
            return finalize_match(
                actor=actor,
                match_id=match_id,
                expected_revision=competition.revision,
                outcome=outcome,
                side_one_score=side_one_score,
                side_two_score=side_two_score,
                winner_position=winner_position,
            )
        except ValidationError:
            current = Competition.objects.values_list("revision", flat=True).get(
                pk=competition.pk
            )
            if attempt or current == competition.revision:
                raise
    raise AssertionError("unreachable")


def recorded_game_row(draw, game_id: int, user) -> dict | None:
    return next(
        (row for row in recorded_rows(draw, user) if row.get("game_id") == game_id),
        None,
    )


def active_seats(game) -> list[LobbySeat]:
    return list(
        game.lobby.seats.filter(vacated_at__isnull=True)
        .select_related("entry__entrant")
        .order_by("seed")
    )


def check_tft_row(game_id: int, seat_ids: frozenset[int]) -> LobbyGame:
    game = LobbyGame.objects.select_related(
        "lobby__rotation__draw__stage__competition"
    ).get(pk=game_id)
    if game.recorded_at is not None:
        raise RowChanged("This game was already recorded.")
    if {seat.pk for seat in active_seats(game)} != seat_ids:
        raise RowChanged(
            "Players in this lobby changed. Check the placements and save again."
        )
    return game


def record_tft_row(
    *, actor, game_id: int, seat_ids: frozenset[int], placements: dict[int, int]
) -> LobbyGame:
    """Record against the current revision once the lobby's players still hold."""
    for attempt in range(2):
        game = check_tft_row(game_id, seat_ids)
        competition = game.lobby.rotation.draw.stage.competition
        try:
            return record_tft_game(
                actor=actor,
                game_id=game_id,
                expected_revision=competition.revision,
                placements=placements,
            )
        except ValidationError:
            current = Competition.objects.values_list("revision", flat=True).get(
                pk=competition.pk
            )
            if attempt or current == competition.revision:
                raise
    raise AssertionError("unreachable")
