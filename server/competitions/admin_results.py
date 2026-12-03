"""Match-day Results tab: rows that can be recorded now, and recorded results."""

from django.db.models import Max, Prefetch
from django.urls import reverse

from .admin_workspace import match_card, recordable, round_label
from .models import (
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
    slots = MatchSlot.objects.select_related(
        "entry__entrant", "resolved_entry__entrant", "source_match"
    )
    return (
        Match.objects.filter(round__draw=draw)
        .select_related(
            "round__draw__stage__competition", "round__group", "round__tie_resolution"
        )
        .prefetch_related(Prefetch("slots", queryset=slots))
    )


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


def recorded_rows(draw, user) -> list[dict]:
    rows = []
    for match in (
        _matches(draw)
        .filter(status=Match.Status.FINAL)
        .exclude(outcome__in=(Match.Outcome.BYE, Match.Outcome.EMPTY))
        .exclude(round__state=Round.State.SUPERSEDED)
    ):
        card = match_card(match, user)
        rows.append(
            {
                "kind": "match",
                "label": _match_label(card, match),
                "correct_url": card["result_url"]
                if card["result_label"] == "Correct result"
                else None,
                "at": match.completed_at,
            }
        )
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
