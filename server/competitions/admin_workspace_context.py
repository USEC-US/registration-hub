from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Prefetch
from django.http import Http404
from django.urls import reverse

from .admin_results import results_context
from .admin_shared import _selected_stage, _stage_action_url, _stage_context_id
from .admin_workspace import (
    grand_final_policy_label,
    match_card,
    place_double_elimination,
    reset_final_changes_display,
    result_summary,
    round_label,
    series_label,
    swiss_workspace,
    tft_workspace,
    workspace_url,
)
from .forms import TIEBREAK_CHOICES
from .models import Match, MatchSlot, Round, Stage, StageDraw
from .qualification import stage_qualification
from .round_robin_commands import group_standings
from .stage_commands import (
    _configured_incoming_count,
    validate_stage_field,
    validate_stage_plan,
)
from .tft_commands import tft_count_warning, tft_outgoing_count, tft_points_warning


def build_workspace_context(
    request,
    competition,
    *,
    has_competition_change,
    can_view_matches,
    opts,
):
    stage = _selected_stage(request, competition)
    draw = (
        stage.draws.exclude(state=StageDraw.State.SUPERSEDED).first() if stage else None
    )
    entrants = list(competition.entrants.filter(is_selected=True).order_by("pk"))
    published = bool(stage and stage.published_at)
    can_manage = has_competition_change and not competition.ended_at
    can_operate = (
        not competition.ended_at
        and can_view_matches
        and request.user.has_perm("competitions.change_match")
    )
    can_view_changes = request.user.has_perm("competitions.view_changeset")
    selected_stage_id = _stage_context_id(request, stage)
    url = workspace_url(competition.pk, stage_id=selected_stage_id)
    selected_tab = request.GET.get("tab", "bracket" if draw else "setup")
    if selected_tab not in (
        "setup",
        "entrants",
        "bracket",
        "results",
        "standings",
        "changes",
    ):
        raise Http404
    if selected_tab == "changes" and not can_view_changes:
        raise PermissionDenied
    has_results = bool(
        can_view_matches and draw and draw.state == StageDraw.State.PUBLISHED
    )
    if selected_tab == "results" and not has_results:
        raise Http404
    is_swiss = bool(
        stage
        and stage.format in (Stage.Format.SWISS_FIXED, Stage.Format.SWISS_THRESHOLD)
    )
    swiss_display = swiss_workspace(draw) if draw and is_swiss else None
    is_tft = bool(stage and stage.format == Stage.Format.TFT)
    tft_display = (
        tft_workspace(draw, actor=request.user if can_manage else None)
        if draw and is_tft and can_view_matches
        else None
    )
    groups = list(draw.groups.all()) if draw else []
    selected_group = None
    if groups:
        requested = request.GET.get("group", str(groups[0].pk))
        selected_group = next((g for g in groups if str(g.pk) == requested), None)
        if selected_group is None:
            raise Http404
    steps = [
        (
            "Set up",
            "Name the stage and choose how many games decide a match.",
            "configure_detail",
            bool(stage),
        ),
        (
            "Choose entrants",
            "Select approved players or teams for this division.",
            "entrants_detail",
            len(entrants) >= 2,
        ),
        (
            "Seed the bracket",
            "Arrange entrants or shuffle once, then review the saved bracket.",
            "draw_detail",
            bool(draw),
        ),
        (
            "Publish",
            "Make the reviewed bracket visible and open match scoring.",
            "publish_detail",
            published,
        ),
    ]
    setup_steps = []
    next_step = next((index for index, step in enumerate(steps) if not step[3]), None)
    for index, (label, description, action_name, done) in enumerate(steps):
        available = (
            can_manage
            and not published
            and (index == 0 or all(item[3] for item in steps[:index]))
        )
        setup_steps.append(
            {
                "number": index + 1,
                "label": label,
                "description": description,
                "url": _stage_action_url(
                    reverse(
                        f"admin:competitions_competition_{action_name}",
                        args=[competition.pk],
                    ),
                    selected_stage_id,
                )
                if available
                else None,
                "done": done,
                "current": index == next_step,
            }
        )
    primary_action = (
        setup_steps[next_step] if next_step is not None and can_manage else None
    )
    entries = [
        {
            "seed": None,
            "name": item.display_name,
            "status": item.get_status_display(),
            "entrant": item,
        }
        for item in entrants
    ]
    rounds_by_section = {}
    section_grid = {}
    all_cards = []
    round_choices = []
    selected_round_id = None
    if draw:
        entries = [
            {
                "seed": item.seed,
                "name": item.entrant.display_name,
                "status": item.entrant.get_status_display(),
                "entrant": item.entrant,
            }
            for item in draw.entries.select_related("entrant").order_by("seed")
        ]
    if draw and can_view_matches:
        slots = MatchSlot.objects.select_related(
            "entry__entrant", "resolved_entry__entrant", "source_match"
        )
        matches = Match.objects.select_related(
            "round__draw__stage__competition"
        ).prefetch_related(Prefetch("slots", queryset=slots))
        draw_rounds = list(
            draw.rounds.select_related(
                "draw__stage", "tie_resolution"
            ).prefetch_related(Prefetch("matches", queryset=matches))
        )
        if selected_group:
            draw_rounds = [r for r in draw_rounds if r.group_id == selected_group.pk]
            round_choices = [
                (r.pk, round_label(r, last_round_number=0)) for r in draw_rounds
            ]
            if round_choices:
                requested = request.GET.get("round", str(round_choices[0][0]))
                selected_round_id = next(
                    (pk for pk, _ in round_choices if str(pk) == requested), None
                )
                if selected_round_id is None:
                    raise Http404
        last_round_numbers = {}
        for round_ in draw_rounds:
            last_round_numbers[round_.section] = max(
                round_.number, last_round_numbers.get(round_.section, 0)
            )
        for round_ in draw_rounds:
            cards = [match_card(match, request.user) for match in round_.matches.all()]
            all_cards.extend(cards)
            if selected_round_id is not None and round_.pk != selected_round_id:
                continue
            rounds_by_section.setdefault(round_.section, []).append(
                {
                    "id": round_.pk,
                    "label": round_label(
                        round_,
                        last_round_number=last_round_numbers[round_.section],
                    ),
                    "series_length": round_.series_length_override
                    or stage.default_series_length,
                    "series_label": series_label(
                        round_.series_mode_override or stage.series_mode,
                        round_.series_length_override or stage.default_series_length,
                    ),
                    "resting_entries": [
                        e.entrant.display_name
                        for e in (
                            round_.tie_resolution.contenders.select_related("entrant")
                            if round_.tie_resolution_id
                            else selected_group.entries.select_related("entrant")
                        )
                        if e.pk
                        not in {
                            s.resolved_entry_id
                            for m in round_.matches.all()
                            for s in m.slots.all()
                        }
                    ]
                    if selected_group
                    else [],
                    "state": round_.get_state_display(),
                    "series_url": reverse(
                        "admin:competitions_round_series_detail", args=[round_.pk]
                    )
                    if can_operate
                    and published
                    and round_.state == Round.State.PUBLISHED
                    and (
                        not round_.tie_resolution_id
                        or round_.tie_resolution.state != "SUPERSEDED"
                    )
                    and not any(
                        match.started_at and match.series_length_override is None
                        for match in round_.matches.all()
                    )
                    else None,
                    "matches": cards,
                }
            )
        if stage.format == Stage.Format.DOUBLE_ELIMINATION:
            section_grid = place_double_elimination(rounds_by_section)
        if published:
            primary_action = next(
                (
                    {
                        "url": card["result_url"],
                        "label": f"Enter result · {card['short_code']}",
                        "hint": card["title"],
                    }
                    for card in all_cards
                    if card["result_url"] and card["result_label"] == "Enter result"
                ),
                None,
            )
    changes_page = None
    group_display = None
    if selected_group:
        state = group_standings(selected_group)
        entry_names = dict(
            selected_group.entries.values_list("pk", "entrant__display_name")
        )
        tied_ids = {pk for tie in state["cutoff_ties"] for pk in tie["entry_ids"]}
        group_display = {
            "group": selected_group,
            "state": state["qualification_state"],
            "rows": [
                {
                    "row": row,
                    "name": entry_names[row.entry_id],
                    "qualification": "Provisional"
                    if state["qualification_state"] == "PROVISIONAL"
                    else "Qualified"
                    if row.entry_id in state["qualifiers"]
                    else "Tied"
                    if row.entry_id in tied_ids
                    else "Not qualified",
                }
                for row in state["standings"]
            ],
            "qualifiers": [entry_names[pk] for pk in state["qualifiers"]],
            "tie_url": reverse(
                "admin:competitions_group_tie_preview", args=[selected_group.pk]
            )
            if can_manage
            and published
            and any(t["resolution_id"] is None for t in state["cutoff_ties"])
            else None,
            "resolutions": selected_group.tie_resolutions.all(),
        }
    if selected_tab == "changes":
        changes_page = Paginator(
            competition.changes.select_related("actor").order_by("-revision"), 25
        ).get_page(request.GET.get("page"))
        changes_page.object_list = [
            {
                "created_at": change.created_at,
                "label": change.kind.replace("_", " ").capitalize(),
                "actor": str(change.actor) if change.actor else "System",
                "internal_reason": change.internal_reason,
                "before": result_summary(change.private_data.get("before")),
                "after": result_summary(
                    change.private_data.get("after")
                    or change.public_data.get("after")
                    or (
                        change.public_data
                        if "side_one_score" in change.public_data
                        else None
                    )
                ),
                "resets": [
                    result_summary(item)
                    for item in change.private_data.get("reset_matches", [])
                ],
                "activation_changes": reset_final_changes_display(
                    change.private_data.get("reset_final_changes", [])
                ),
                "url": reverse(
                    "admin:competitions_match_change",
                    args=[change.private_data["match_id"]],
                )
                if change.private_data.get("match_id") and can_view_matches
                else None,
            }
            for change in changes_page
        ]
    stages = list(competition.stages.prefetch_related("group_plans"))
    plan_locked = bool(stages and stages[0].published_at)
    plan_error = None
    plan_rows = []
    for item in stages:
        saved_draw = item.draws.exclude(state="SUPERSEDED").first()
        incoming = (
            saved_draw.entries.count()
            if saved_draw
            else (_configured_incoming_count(competition, item.sequence) or None)
        )
        saved_groups = list(saved_draw.groups.all()) if saved_draw else []
        outgoing = (
            sum(p.qualifying_places for p in item.group_plans.all())
            if item.format == "ROUND_ROBIN"
            else None
            if item.format == Stage.Format.SWISS_THRESHOLD
            else item.advancement_count
        )
        plan_rows.append(
            {
                "stage": item,
                "groups": [
                    {
                        "name": group.name,
                        "size": group.entries.count(),
                        "qualifying_places": group.qualifying_places,
                    }
                    for group in saved_groups
                ]
                if saved_groups
                else list(item.group_plans.all()),
                "incoming_count": incoming,
                "outgoing_count": outgoing if item.sequence < len(stages) else None,
                "configure_url": _stage_action_url(
                    reverse(
                        "admin:competitions_competition_configure_detail",
                        args=[competition.pk],
                    ),
                    item.pk,
                ),
                "remove_url": reverse(
                    "admin:competitions_stage_remove",
                    args=[competition.pk, item.pk],
                )
                if not item.draws.exists()
                else None,
            }
        )
        incoming = outgoing
    try:
        validate_stage_plan(competition)
    except ValidationError as error:
        plan_error = " ".join(error.messages)
    qualification = (
        stage_qualification(draw) if draw and draw.state == "PUBLISHED" else None
    )
    entry_names = (
        dict(draw.entries.values_list("pk", "entrant__display_name")) if draw else {}
    )
    qualification_display = (
        {
            **qualification,
            "qualifier_names": [
                entry_names[i] for i in qualification["qualifier_entry_ids"]
            ],
            "placement_names": [
                [entry_names[i] for i in band] for band in qualification["bands"]
            ],
        }
        if qualification
        else None
    )
    waiting_reason = None
    if stage and stage.sequence > 1 and not draw:
        previous = competition.stages.get(sequence=stage.sequence - 1)
        source = previous.draws.filter(state="PUBLISHED").first()
        source_qualification = stage_qualification(source) if source else None
        if (
            source_qualification
            and source_qualification["qualification_state"] == "RESOLVED"
        ):
            qualified = len(source_qualification["qualifier_entry_ids"])
            quota = (
                tft_outgoing_count(previous, source.entries.count())
                if previous.format == Stage.Format.TFT
                else None
            )
            try:
                if quota is not None and qualified != quota:
                    short = (
                        "A lobby could not fill its cutoff"
                        if previous.tft_advancement_mode
                        == Stage.TftAdvancementMode.PER_LOBBY
                        else "Too few eligible entrants to fill the quota"
                    )
                    raise ValidationError(
                        f"{short}: {qualified} entrants "
                        f"qualified but {previous.name} advances {quota}."
                    )
                validate_stage_field(stage, qualified)
            except ValidationError as error:
                waiting_reason = " ".join(error.messages)
                primary_action = None
            else:
                waiting_reason = "Ready for a saved random draw"
        else:
            waiting_reason = (
                source_qualification["block_reason"] if source_qualification else None
            ) or "Waiting for previous stage"
        if can_manage and waiting_reason == "Ready for a saved random draw":
            primary_action = {
                "url": reverse(
                    "admin:competitions_stage_generate",
                    args=[competition.pk, stage.pk],
                ),
                "label": "Generate next stage draw",
            }
    if stage and stage.sequence > 1:
        setup_steps[1]["url"] = None
        setup_steps[2]["url"] = (
            reverse(
                "admin:competitions_stage_generate", args=[competition.pk, stage.pk]
            )
            if can_manage
            and (not draw or draw.state == "DRAFT")
            and (draw is not None or waiting_reason == "Ready for a saved random draw")
            else None
        )
    if plan_locked:
        setup_steps[0]["url"] = None
        setup_steps[1]["url"] = None
    if draw and draw.state == "DRAFT" and can_manage:
        primary_action = {
            "url": _stage_action_url(
                reverse(
                    "admin:competitions_competition_publish_detail",
                    args=[competition.pk],
                ),
                selected_stage_id,
            ),
            "label": "Publish saved draw",
        }
    if swiss_display and can_manage and draw.state == StageDraw.State.PUBLISHED:
        if swiss_display["round"] and swiss_display["round"].state == Round.State.DRAFT:
            primary_action = {
                "label": "Publish saved Swiss round",
                "url": reverse(
                    "admin:competitions_swiss_publish",
                    args=[competition.pk, stage.pk],
                ),
            }
        elif swiss_display["can_generate"]:
            primary_action = {
                "label": "Generate next Swiss round",
                "url": reverse(
                    "admin:competitions_swiss_generate",
                    args=[competition.pk, stage.pk],
                ),
            }
    if tft_display and can_manage and draw.state == StageDraw.State.PUBLISHED:
        if tft_display["publish_url"]:
            primary_action = {
                "label": "Publish saved TFT rotation",
                "url": tft_display["publish_url"],
            }
        elif tft_display["generate_url"]:
            primary_action = {
                "label": "Generate next TFT rotation",
                "url": tft_display["generate_url"],
            }
    for entry in entries:
        entry["transition_url"] = (
            reverse(
                "admin:competitions_entrant_transition",
                args=[competition.pk, entry["entrant"].pk],
            )
            if can_manage
            else None
        )
    return {
        **(
            results_context(competition, stage, draw, request.user)
            if selected_tab == "results"
            else {}
        ),
        "opts": opts,
        "original": competition,
        "title": f"{competition.tournament_game.tournament.name} · {competition.tournament_game.game.name}",
        "competition": competition,
        "end_url": reverse(
            "admin:competitions_competition_end",
            args=[competition.pk, stage.pk],
        )
        if can_manage and stage and stage.published_at
        else None,
        "reopen_url": reverse(
            "admin:competitions_competition_reopen", args=[competition.pk]
        )
        if competition.ended_at
        and has_competition_change
        and request.user.has_perm("competitions.change_match")
        else None,
        "stage": stage,
        "swiss_display": swiss_display,
        "tft_display": tft_display,
        "tft_points_warning": tft_points_warning(stage) if is_tft else "",
        "tft_count_warning": tft_count_warning(competition),
        "swiss_generate_url": reverse(
            "admin:competitions_swiss_generate", args=[competition.pk, stage.pk]
        )
        if is_swiss and can_manage and draw and draw.state == "PUBLISHED"
        else None,
        "selected_stage_id": selected_stage_id,
        "stages": stages,
        "stage_links": [
            {
                "stage": item,
                "url": workspace_url(competition.pk, selected_tab, stage_id=item.pk),
                "current": stage is not None and item.pk == stage.pk,
            }
            for item in stages
        ],
        "plan_rows": plan_rows,
        "plan_locked": plan_locked,
        "plan_error": plan_error,
        "waiting_reason": waiting_reason,
        "qualification_display": qualification_display,
        "qualification_tie_url": reverse(
            "admin:competitions_draw_tie_preview", args=[draw.pk]
        )
        if draw
        and can_manage
        and qualification
        and any(
            t["resolution_id"] is None and t["group_id"] is None
            for t in qualification["cutoffs"]
        )
        else None,
        "add_stage_url": reverse(
            "admin:competitions_competition_configure_detail",
            args=[competition.pk],
        )
        + f"?sequence={len(stages) + 1}",
        "reorder_url": reverse(
            "admin:competitions_stages_order", args=[competition.pk]
        ),
        "grand_final_policy": grand_final_policy_label(stage),
        "stage_series_label": series_label(
            stage.series_mode, stage.default_series_length
        )
        if stage
        else "",
        "rule_labels": [dict(TIEBREAK_CHOICES)[rule] for rule in stage.tiebreaks]
        if stage
        else [],
        "groups": groups,
        "round_choices": round_choices,
        "selected_round_id": selected_round_id,
        "selected_group": selected_group,
        "group_display": group_display,
        "draw": draw,
        "workspace_url": url,
        "group_base_url": workspace_url(
            competition.pk, selected_tab, stage_id=selected_stage_id
        ),
        "bracket_url": workspace_url(
            competition.pk, "bracket", stage_id=selected_stage_id
        ),
        "setup_url": workspace_url(competition.pk, "setup", stage_id=selected_stage_id),
        "tab": selected_tab,
        "tabs": [
            {
                "label": label,
                "url": workspace_url(competition.pk, tab, stage_id=selected_stage_id),
                "active": tab == selected_tab,
            }
            for tab, label in [
                ("bracket", "Bracket & matches"),
                ("results", "Results"),
                ("standings", "Standings"),
                ("entrants", "Entrants"),
                ("setup", "Setup"),
                ("changes", "Changes"),
            ]
            if (tab != "changes" or can_view_changes)
            and (tab != "results" or has_results)
            and (
                tab != "standings"
                or groups
                or is_swiss
                or is_tft
                or (stage and stage.advancement_count)
            )
        ],
        "can_manage": can_manage,
        "can_view_matches": can_view_matches,
        "primary_action": primary_action,
        "setup_steps": setup_steps,
        "entrants_url": setup_steps[1]["url"],
        "entries": entries,
        "bracket_sections": [
            {
                "kind": section,
                "rounds": rounds_by_section[section],
                "grid": section_grid.get(section),
            }
            for section in Round.Section
            if section in rounds_by_section
        ],
        "participant_count": len(entries),
        "completed_count": sum(
            card["status"] in ("Completed", "Bye", "No contest") for card in all_cards
        ),
        "total_count": len(all_cards),
        "changes_page": changes_page,
        "public_url": f"{settings.UNFOLD.get('SITE_URL', '').rstrip('/')}/tournaments/{competition.tournament_game.tournament.slug}/games/{competition.tournament_game_id}/bracket"
        if published and competition.tournament_game.tournament.is_published
        else None,
    }
