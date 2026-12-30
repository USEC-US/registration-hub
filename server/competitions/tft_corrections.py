from collections.abc import Mapping, Sequence

from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from config.organizers import require_organizer

from .command_support import (
    _check_revision,
    _lock_competition,
    _record_change,
)
from .models import (
    GamePlacement,
    Lobby,
    LobbyGame,
    LobbyRotation,
    LobbySeat,
    StageDraw,
)
from .tft import TftStanding, standings_fingerprint, targeted_move
from .tft_standings import (
    _build_rotation,
    _seed_order,
    _validate_game_placements,
    tft_eligible_leader,
    tft_qualification,
    tft_stage_finished,
    tft_standings,
)

TFT_CORRECTION_SALT = "competitions.tft_correction"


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
    from .handoff_commands import apply_handoff_impact, public_handoff_impact
    from .match_commands import _update_stage_completion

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
