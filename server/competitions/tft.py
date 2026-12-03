"""Pure TFT lobby sizing, seed placement, standings and handoff calculations."""

import hashlib
import json
from collections import defaultdict
from collections.abc import Container, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace

TFT_MAX_ENTRANTS = 1024
LOBBY_MAX = 8
LOBBY_MIN = 6


class TftFieldError(ValueError):
    pass


@dataclass(frozen=True)
class TftPlacement:
    stage_sequence: int
    game_number: int
    entry_id: int
    recorded: int
    points: int
    carried: bool


@dataclass(frozen=True)
class TftStanding:
    entry_id: int
    rank: int
    points: int
    carried_points: int
    firsts: int
    top_fours: int
    placement_counts: tuple[int, ...]
    placements: tuple[int | None, ...]


def lobby_sizes(n: int) -> list[int]:
    if n < LOBBY_MIN or n > TFT_MAX_ENTRANTS:
        raise TftFieldError(f"TFT needs 6 to {TFT_MAX_ENTRANTS} entrants, got {n}.")
    count = -(-n // LOBBY_MAX)
    base, extra = divmod(n, count)
    if base < LOBBY_MIN:
        raise TftFieldError(f"{n} entrants would leave a lobby under {LOBBY_MIN}.")
    return [base + 1] * extra + [base] * (count - extra)


def place_seeds(seed_order: Sequence[int], method: str) -> list[list[int]]:
    sizes = lobby_sizes(len(seed_order))
    if method == "STACKED":
        it = iter(seed_order)
        return [[next(it) for _ in range(s)] for s in sizes]
    if method != "SNAKE":
        raise ValueError(f"Unknown placement method: {method}")
    lobbies: list[list[int]] = [[] for _ in sizes]
    pending = list(seed_order)
    forward = True
    while pending:
        row = range(len(sizes)) if forward else range(len(sizes) - 1, -1, -1)
        for i in row:
            if pending and len(lobbies[i]) < sizes[i]:
                lobbies[i].append(pending.pop(0))
        forward = not forward
    return lobbies


def recorded_placement(in_game: int, seated: int) -> int:
    if not 1 <= seated <= LOBBY_MAX or not 1 <= in_game <= seated:
        raise ValueError(f"Invalid placement {in_game} in a lobby of {seated}.")
    return in_game + LOBBY_MAX - seated


def rank_tft(
    entry_seeds: Mapping[int, int],
    placements: Iterable[TftPlacement],
    pool_games: Sequence[tuple[int, int]],
    *,
    preset: str,
) -> list[TftStanding]:
    if preset not in ("SIMPLE", "RIOT"):
        raise ValueError(f"Unknown tiebreak preset: {preset}")
    by_entry: dict[int, dict[tuple[int, int], TftPlacement]] = defaultdict(dict)
    for p in placements:
        by_entry[p.entry_id][(p.stage_sequence, p.game_number)] = p

    rows = []
    for entry_id, seed in entry_seeds.items():
        mine = by_entry[entry_id]
        placed = tuple(mine[g].recorded if g in mine else None for g in pool_games)
        counts = tuple(placed.count(n) for n in range(1, LOBBY_MAX + 1))
        firsts, top_fours = counts[0], sum(counts[:4])
        points = sum(p.points for p in mine.values())
        recent = [p or LOBBY_MAX + 1 for p in reversed(placed)]
        if preset == "SIMPLE":
            key = (-points, -firsts, -top_fours, *recent, seed)
        else:
            key = (
                -points,
                -(firsts + top_fours),
                *(-c for c in counts),
                *recent,
                seed,
            )
        carried = sum(p.points for p in mine.values() if p.carried)
        rows.append((key, entry_id, points, carried, firsts, top_fours, counts, placed))

    rows.sort(key=lambda r: r[:2])  # entry_id breaks seed collisions from vacated seats
    return [TftStanding(r[1], rank, *r[2:]) for rank, r in enumerate(rows, start=1)]


def checkmate_winner(
    placements: Iterable[TftPlacement],
    game_winners: Mapping[int, int],
    threshold: int,
    eligible: Container[int],
) -> tuple[int, int] | None:
    """(entry_id, game_number) of the first eligible player to finish a game in-game
    1st while already at the threshold; carried points count from the start."""
    points: dict[int, int] = defaultdict(int)
    games: dict[int, list[TftPlacement]] = defaultdict(list)
    for p in placements:
        if p.carried:
            points[p.entry_id] += p.points
        else:
            games[p.game_number].append(p)
    for number in sorted(games):
        winner = game_winners.get(number)
        if winner in eligible and points[winner] >= threshold:
            return winner, number
        for p in games[number]:
            points[p.entry_id] += p.points
    return None


def checkmate_order(standings: Sequence[TftStanding], winner: int) -> list[TftStanding]:
    """The Checkmate winner ranks 1st; everyone else keeps their points order."""
    ordered = sorted(standings, key=lambda s: s.entry_id != winner)
    return [replace(s, rank=rank) for rank, s in enumerate(ordered, start=1)]


def standings_fingerprint(standings: Sequence[TftStanding]) -> str:
    payload = json.dumps([asdict(s) for s in standings], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def overall_qualifiers(
    standings: Sequence[TftStanding], count: int, eligible: Container[int]
) -> list[int]:
    return [s.entry_id for s in standings if s.entry_id in eligible][:count]


def lobby_qualifiers(
    standings: Sequence[TftStanding],
    lobbies: Sequence[Sequence[int]],
    count: int,
    eligible: Container[int],
) -> list[int]:
    """Top `count` eligible entrants per lobby, ordered rank 1s, then rank 2s, ... by standing."""
    position = {s.entry_id: i for i, s in enumerate(standings)}
    picked = []
    for lobby in lobbies:
        ranked = sorted((e for e in lobby if e in eligible), key=position.__getitem__)
        picked += [(i, position[e], e) for i, e in enumerate(ranked[:count])]
    return [e for _, _, e in sorted(picked)]


def targeted_move(
    lobbies: Mapping[int, Sequence[tuple[int, int]]],
) -> tuple[int, int, int] | None:
    short = min(
        (n for n, seats in lobbies.items() if len(seats) < LOBBY_MIN), default=None
    )
    if short is None:
        return None
    largest = min(lobbies, key=lambda n: (-len(lobbies[n]), n))
    if len(lobbies[largest]) < LOBBY_MIN + 1:
        return None
    entry_id, _ = max(lobbies[largest], key=lambda seat: seat[1])
    return entry_id, largest, short
