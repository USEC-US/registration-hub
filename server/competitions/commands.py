from __future__ import annotations

import secrets
from collections.abc import Sequence

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from config.organizers import require_organizer
from registrations.models import Registration
from tournaments.models import TournamentGame

from .command_support import (
    MAX_ENTRANTS,
    MAX_MATCHES,
    _check_revision,
    _lock_competition,
    _persist_stage_draw,
    _record_change,
    _stage_for_command,
    _supersede_draws,
    _validate_best_of,
    _validate_stage_sequence,
)
from .elimination import (
    LoserSlot,
    SeedSlot,
    generate_double_elimination,
    generate_single_elimination,
)
from .match_commands import (
    _resolve_automatic_matches,
    finalize_match,
    save_match_progress,
    schedule_match,
    set_match_series_length,
    set_round_series_length,
    start_match,
)
from .match_corrections import (
    apply_correction,
    preview_correction,
    review_correction_preview,
)
from .models import (
    NON_TFT_STAGE_FIELDS,
    Competition,
    CompetitionEntrant,
    LobbyRotation,
    Match,
    MatchSlot,
    Round,
    Stage,
    StageDraw,
)
from .result_projection import _ordered_matches
from .tft import TFT_MAX_ENTRANTS

__all__ = [
    "apply_correction",
    "configure_elimination",
    "create_competition",
    "finalize_match",
    "preview_correction",
    "publish_draw",
    "review_correction_preview",
    "save_elimination_draw",
    "save_match_progress",
    "schedule_match",
    "select_entrants",
    "set_match_series_length",
    "set_round_series_length",
    "start_match",
]


def create_competition(*, actor, tournament_game_id: int) -> Competition:
    require_organizer(actor, "competitions.add_competition")
    with transaction.atomic():
        division = TournamentGame.objects.select_for_update().get(pk=tournament_game_id)
        if Competition.objects.filter(tournament_game=division).exists():
            raise ValidationError("This division already has a competition.")
        competition = Competition.objects.create(tournament_game=division)
        _record_change(
            competition,
            actor=actor,
            kind="competition_created",
            private_data={"tournament_game_id": division.pk},
        )
        return competition


def configure_elimination(
    *,
    actor,
    competition_id: int,
    expected_revision: int,
    name: str,
    default_series_length: int,
    format: str,
    grand_final_policy: str = "",
    stage_sequence: int = 1,
) -> Stage:
    require_organizer(actor, "competitions.change_competition")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        raise ValidationError({"name": "Enter a stage name of at most 100 characters."})
    name = name.strip()
    _validate_elimination_setup(format, grand_final_policy)
    _validate_best_of(default_series_length)
    with transaction.atomic():
        competition = _lock_competition(competition_id)
        _check_revision(competition, expected_revision)
        _validate_stage_sequence(competition, stage_sequence)
        stage = (
            Stage.objects.select_for_update()
            .filter(competition=competition, sequence=stage_sequence)
            .first()
        )
        fixture_rules_changed = bool(
            stage
            and (
                stage.format != format or stage.grand_final_policy != grand_final_policy
            )
        )
        if stage and stage.published_at:
            raise ValidationError("Published stage setup is locked.")
        if stage is None:
            stage = Stage.objects.create(
                competition=competition,
                sequence=stage_sequence,
                name=name,
                format=format,
                grand_final_policy=grand_final_policy,
                series_mode=Stage.SeriesMode.BEST_OF,
                default_series_length=default_series_length,
            )
        else:
            if stage.format != format:
                stage.group_plans.all().delete()
            stage.swiss_round_count = None
            stage.swiss_win_target = None
            stage.swiss_loss_limit = None
            if stage.format in (
                Stage.Format.SWISS_FIXED,
                Stage.Format.SWISS_THRESHOLD,
                Stage.Format.TFT,
            ):
                stage.advancement_count = None
            for key, value in NON_TFT_STAGE_FIELDS.items():
                setattr(stage, key, value)
            stage.format = format
            stage.series_mode = Stage.SeriesMode.BEST_OF
            stage.grand_final_policy = grand_final_policy
            stage.name = name
            stage.default_series_length = default_series_length
            stage.save(
                update_fields=(
                    "name",
                    "default_series_length",
                    "format",
                    "series_mode",
                    "grand_final_policy",
                    "swiss_round_count",
                    "swiss_win_target",
                    "swiss_loss_limit",
                    "advancement_count",
                    *NON_TFT_STAGE_FIELDS,
                )
            )
        from .stage_commands import _invalidate_drafts

        if fixture_rules_changed:
            _invalidate_drafts(stage)
        _record_change(
            competition,
            actor=actor,
            kind="stage_configured",
            private_data={
                "stage_id": stage.pk,
                "name": stage.name,
                "format": stage.format,
                "grand_final_policy": stage.grand_final_policy,
                "default_series_length": stage.default_series_length,
            },
        )
        return stage


def _entrant_label(registration: Registration) -> tuple[str, str]:
    if registration.tournament_game.is_individual:
        member = next(iter(registration.members.all()), None)
        if member is None:
            raise ValidationError(
                f"Registration {registration.pk} has no player snapshot."
            )
        return member.gamer_tag_snapshot, ""
    display_name = registration.team_name.strip() or registration.team_tag.strip()
    if not display_name:
        raise ValidationError(f"Registration {registration.pk} has no team label.")
    return display_name, registration.team_tag.strip()


def select_entrants(
    *,
    actor,
    competition_id: int,
    expected_revision: int,
    registration_ids: Sequence[int],
) -> list[CompetitionEntrant]:
    require_organizer(actor, "competitions.change_competition")
    unique_ids = list(dict.fromkeys(registration_ids))
    if len(unique_ids) != len(registration_ids):
        raise ValidationError("Choose each registration once.")
    cap = (
        TFT_MAX_ENTRANTS
        if Stage.objects.filter(
            competition_id=competition_id, sequence=1, format=Stage.Format.TFT
        ).exists()
        else MAX_ENTRANTS
    )
    if not 2 <= len(unique_ids) <= cap:
        raise ValidationError(f"Choose between 2 and {cap} entrants.")
    with transaction.atomic():
        competition = _lock_competition(competition_id)
        _check_revision(competition, expected_revision)
        if Stage.objects.filter(
            competition=competition, published_at__isnull=False
        ).exists():
            raise ValidationError("Published entrants cannot change directly.")
        registrations = list(
            Registration.objects.select_for_update()
            .filter(pk__in=unique_ids)
            .select_related("tournament_game")
            .prefetch_related("members")
            .order_by("pk")
        )
        if len(registrations) != len(unique_ids):
            raise ValidationError("One or more registrations no longer exist.")
        by_id = {registration.pk: registration for registration in registrations}
        for registration in registrations:
            if registration.tournament_game_id != competition.tournament_game_id:
                raise ValidationError("Every entrant must belong to this division.")
            if registration.status != Registration.Status.APPROVED:
                raise ValidationError("Only approved registrations can enter a draw.")
        _supersede_draws(
            StageDraw.objects.filter(
                stage__competition=competition, state=StageDraw.State.DRAFT
            )
        )
        first = competition.stages.filter(
            sequence=1, format=Stage.Format.ROUND_ROBIN
        ).first()
        if first:
            plans = list(first.group_plans.all())
            if (
                plans
                and all(p.size is not None for p in plans)
                and sum(p.size for p in plans) != len(unique_ids)
            ):
                first.group_plans.all().delete()
        competition.entrants.update(is_selected=False)
        entrants = []
        for registration_id in unique_ids:
            registration = by_id[registration_id]
            display_name, display_tag = _entrant_label(registration)
            entrants.append(
                CompetitionEntrant.objects.update_or_create(
                    competition=competition,
                    registration=registration,
                    defaults={
                        "display_name": display_name,
                        "display_tag": display_tag,
                        "is_selected": True,
                    },
                )[0]
            )
        _record_change(
            competition,
            actor=actor,
            kind="entrants_selected",
            private_data={"registration_ids": unique_ids},
        )
        return entrants


def save_elimination_draw(
    *,
    actor,
    competition_id: int,
    expected_revision: int,
    entrant_order: Sequence[int] | None = None,
    randomize: bool = False,
    stage_id: int | None = None,
) -> StageDraw:
    require_organizer(actor, "competitions.change_competition")
    with transaction.atomic():
        competition = _lock_competition(competition_id)
        _check_revision(competition, expected_revision)
        stage = _stage_for_command(competition, stage_id)
        if stage.sequence != 1:
            raise ValidationError(
                "Generate later draws from the previous stage's qualifiers."
            )
        if stage.published_at:
            raise ValidationError("The published draw cannot be replaced directly.")
        entrants = list(
            CompetitionEntrant.objects.select_for_update()
            .filter(
                competition=competition,
                is_selected=True,
                status=CompetitionEntrant.Status.ACTIVE,
            )
            .order_by("pk")
        )
        if not 2 <= len(entrants) <= MAX_ENTRANTS:
            raise ValidationError(f"Choose between 2 and {MAX_ENTRANTS} entrants.")
        entrant_ids = [entrant.pk for entrant in entrants]
        if randomize:
            ordered_ids = entrant_ids.copy()
            secrets.SystemRandom().shuffle(ordered_ids)
        else:
            ordered_ids = list(entrant_order or ())
            if len(ordered_ids) != len(set(ordered_ids)) or set(ordered_ids) != set(
                entrant_ids
            ):
                raise ValidationError("Manual seeds must include every entrant once.")
        generated = _generate_elimination(stage, len(entrants))
        if sum(len(round_.matches) for round_ in generated) > MAX_MATCHES:
            raise ValidationError("The generated draw exceeds the match limit.")
        draw = _persist_stage_draw(stage, ordered_ids, randomized=randomize)
        _record_change(
            competition,
            actor=actor,
            kind="draw_saved",
            private_data={
                "draw_id": draw.pk,
                "entrant_order": ordered_ids,
                "randomized": randomize,
            },
        )
        return draw


def _persist_elimination_fixtures(draw, entries):
    stage = draw.stage
    generated = _generate_elimination(stage, len(entries))
    if sum(len(r.matches) for r in generated) > MAX_MATCHES:
        raise ValidationError("The generated draw exceeds the match limit.")
    entries_by_seed = {entry.seed: entry for entry in entries}
    matches: dict[tuple[str, int, int], Match] = {}
    for generated_round in generated:
        round_ = Round.objects.create(
            draw=draw,
            number=generated_round.number,
            section=generated_round.section,
        )
        for generated_match in generated_round.matches:
            match = Match.objects.create(
                round=round_,
                number=generated_match.number,
                code=f"{stage.name}-M{len(matches) + 1}",
                status=(
                    Match.Status.CONDITIONAL
                    if round_.section == Round.Section.FINALS and round_.number == 2
                    else Match.Status.PENDING
                ),
            )
            matches[(round_.section, round_.number, match.number)] = match
    # Persist the whole graph before linking either winner or loser routes.
    for generated_round in generated:
        for generated_match in generated_round.matches:
            match = matches[
                (
                    generated_round.section,
                    generated_round.number,
                    generated_match.number,
                )
            ]
            for position, slot in enumerate(generated_match.slots, start=1):
                if isinstance(slot, SeedSlot):
                    entry = entries_by_seed.get(slot.seed)
                    MatchSlot.objects.create(
                        match=match,
                        position=position,
                        entry=entry,
                        is_empty=entry is None,
                        is_resolved=True,
                        resolved_entry=entry,
                    )
                else:
                    MatchSlot.objects.create(
                        match=match,
                        position=position,
                        source_match=matches[
                            (slot.section, slot.round_number, slot.match_number)
                        ],
                        source_outcome=(
                            MatchSlot.SourceOutcome.LOSER
                            if isinstance(slot, LoserSlot)
                            else MatchSlot.SourceOutcome.WINNER
                        ),
                    )
    _resolve_automatic_matches(draw)


def publish_draw(
    *, actor, competition_id: int, expected_revision: int, stage_id: int | None = None
) -> StageDraw:
    require_organizer(actor, "competitions.change_competition")
    with transaction.atomic():
        competition = _lock_competition(competition_id)
        _check_revision(competition, expected_revision)
        stage = _stage_for_command(competition, stage_id)
        from .stage_commands import _require_swiss_successor

        _require_swiss_successor(list(competition.stages.all()))
        if stage.draws.filter(state=StageDraw.State.PUBLISHED).exists():
            raise ValidationError("This stage is already published.")
        draw = (
            StageDraw.objects.select_for_update()
            .filter(stage=stage, state=StageDraw.State.DRAFT)
            .first()
        )
        if draw is None:
            raise ValidationError("Save a new draw before publication.")
        if stage.sequence > 1:
            from .handoff_commands import validate_draw_source

            validate_draw_source(draw)
            registration_ids = list(
                draw.entries.values_list("entrant__registration_id", flat=True)
            )
        else:
            registration_ids = list(
                competition.entrants.filter(is_selected=True)
                .order_by("registration_id")
                .values_list("registration_id", flat=True)
            )
            if set(
                draw.entries.values_list("entrant__registration_id", flat=True)
            ) != set(registration_ids):
                raise ValidationError(
                    "The draw does not contain every selected entrant."
                )
        registrations = list(
            Registration.objects.select_for_update()
            .filter(pk__in=registration_ids)
            .order_by("pk")
        )
        if len(registrations) != len(registration_ids) or any(
            registration.status != Registration.Status.APPROVED
            or registration.tournament_game_id != competition.tournament_game_id
            for registration in registrations
        ):
            raise ValidationError(
                "Every entrant must still be approved for this division."
            )
        if draw.entries.count() != len(registration_ids):
            raise ValidationError("The draw does not contain every selected entrant.")
        from .stage_commands import validate_stage_field

        validate_stage_field(stage, draw.entries.count())
        is_tft = stage.format == Stage.Format.TFT
        if is_tft:
            rotation = (
                draw.rotations.select_for_update()
                .filter(state=LobbyRotation.State.DRAFT, number=1)
                .first()
            )
            if (
                rotation is None
                or draw.rotations.exclude(pk=rotation.pk)
                .filter(state=LobbyRotation.State.DRAFT)
                .exists()
            ):
                raise ValidationError("The saved draw is incomplete.")
        else:
            match_count = Match.objects.filter(round__draw=draw).count()
            slot_count = MatchSlot.objects.filter(match__round__draw=draw).count()
            if match_count == 0 or slot_count != match_count * 2:
                raise ValidationError("The saved draw is incomplete.")
            _validate_saved_draw(draw)
        from .stage_commands import validate_stage_plan

        if not competition.stages.filter(
            sequence=1, published_at__isnull=False
        ).exists():
            validate_stage_plan(competition)
        now = timezone.now()
        draw.state = StageDraw.State.PUBLISHED
        draw.published_at = now
        draw.save(update_fields=("state", "published_at"))
        draw.rounds.filter(state=Round.State.DRAFT).update(
            state=Round.State.PUBLISHED, published_at=now
        )
        tft_public = {}
        if is_tft:
            from .tft_commands import _tft_rotation_payload

            rotation.state = LobbyRotation.State.PUBLISHED
            rotation.published_at = now
            rotation.save(update_fields=("state", "published_at"))
            tft_public = {"tft_rotation": _tft_rotation_payload(rotation)}
        stage.status = Stage.Status.READY
        stage.published_at = stage.published_at or now
        stage.save(update_fields=("status", "published_at"))
        swiss_public = {}
        if stage.format in (Stage.Format.SWISS_FIXED, Stage.Format.SWISS_THRESHOLD):
            from .swiss_commands import _swiss_public_round

            _resolve_automatic_matches(draw)
            swiss_public = _swiss_public_round(
                draw.rounds.get(state=Round.State.PUBLISHED)
            )
        _record_change(
            competition,
            actor=actor,
            kind="draw_published",
            private_data={"draw_id": draw.pk},
            public_data={
                "kind": "draw_published",
                **swiss_public,
                **tft_public,
                "stage_id": stage.pk,
                "draw_id": draw.pk,
                "source_stage_id": draw.source_draw.stage_id
                if draw.source_draw_id
                else None,
            },
        )
        return draw


def _validate_elimination_setup(format: str, grand_final_policy: str) -> None:
    if format not in (Stage.Format.SINGLE_ELIMINATION, Stage.Format.DOUBLE_ELIMINATION):
        raise ValidationError("Choose a supported elimination format.")
    if format == Stage.Format.DOUBLE_ELIMINATION:
        if grand_final_policy not in Stage.GrandFinalPolicy.values:
            raise ValidationError({"grand_final_policy": "Choose reset or no reset."})
    elif grand_final_policy:
        raise ValidationError(
            {"grand_final_policy": "Single elimination has no final policy."}
        )


def _generate_elimination(stage: Stage, count: int):
    _validate_elimination_setup(stage.format, stage.grand_final_policy)
    if not 2 <= count <= MAX_ENTRANTS:
        raise ValidationError(f"Choose between 2 and {MAX_ENTRANTS} entrants.")
    if stage.format == Stage.Format.DOUBLE_ELIMINATION:
        return generate_double_elimination(
            count, grand_final_policy=stage.grand_final_policy
        )
    return generate_single_elimination(count)


def _validate_saved_draw(draw: StageDraw) -> None:
    if draw.stage.format in (Stage.Format.SWISS_FIXED, Stage.Format.SWISS_THRESHOLD):
        from .swiss_commands import validate_swiss_draw

        validate_swiss_draw(draw)
        return
    if draw.stage.format == Stage.Format.ROUND_ROBIN:
        seeds = list(draw.entries.order_by("seed").values_list("seed", flat=True))
        if seeds != list(range(1, len(seeds) + 1)):
            raise ValidationError("The saved draw has invalid seeds.")
        from .round_robin_commands import validate_round_robin_draw
        from .stage_commands import resolve_group_sizes

        plans = list(draw.stage.group_plans.all())
        sizes = resolve_group_sizes(
            [(p.name, p.size, p.qualifying_places) for p in plans], len(seeds)
        )
        if [
            (g.name, g.entries.count(), g.qualifying_places) for g in draw.groups.all()
        ] != [
            (p.name, size, p.qualifying_places)
            for p, size in zip(plans, sizes, strict=True)
        ]:
            raise ValidationError(
                "The saved groups do not match the locked stage plan."
            )
        validate_round_robin_draw(draw)
        return
    entries = list(draw.entries.order_by("seed"))
    if [entry.seed for entry in entries] != list(range(1, len(entries) + 1)):
        raise ValidationError("The saved draw has invalid seeds.")
    expected = _generate_elimination(draw.stage, len(entries))
    matches = _ordered_matches(draw, include_drafts=True)
    by_key = {(m.round.section, m.round.number, m.number): m for m in matches}
    expected_keys = {
        (r.section, r.number, m.number) for r in expected for m in r.matches
    }
    if set(by_key) != expected_keys or set(
        draw.rounds.values_list("section", "number")
    ) != {(r.section, r.number) for r in expected}:
        raise ValidationError(
            "The saved draw does not match the stage format and policy."
        )
    entries_by_seed = {entry.seed: entry.pk for entry in entries}
    for round_ in expected:
        for generated in round_.matches:
            match = by_key[(round_.section, round_.number, generated.number)]
            slots = list(match.slots.order_by("position"))
            if [slot.position for slot in slots] != [1, 2]:
                raise ValidationError("The saved draw is incomplete.")
            for slot, source in zip(slots, generated.slots):
                if isinstance(source, SeedSlot):
                    entry_id = entries_by_seed.get(source.seed)
                    valid = (
                        slot.entry_id == entry_id
                        and slot.source_match_id is None
                        and slot.is_empty == (entry_id is None)
                        and slot.source_outcome == ""
                    )
                else:
                    source_match = by_key[
                        (source.section, source.round_number, source.match_number)
                    ]
                    outcome = (
                        MatchSlot.SourceOutcome.LOSER
                        if isinstance(source, LoserSlot)
                        else MatchSlot.SourceOutcome.WINNER
                    )
                    valid = (
                        slot.source_match_id == source_match.pk
                        and slot.source_outcome == outcome
                        and slot.entry_id is None
                        and not slot.is_empty
                    )
                if not valid:
                    raise ValidationError(
                        "The saved draw routing does not match the stage format and policy."
                    )
