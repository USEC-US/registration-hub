from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404, HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from unfold.admin import TabularInline
from unfold.decorators import action

from config.organizers import require_organizer
from tournaments.admin import OrganizerStaffAdmin
from tournaments.models import TournamentGame

from .admin_lifecycle import LifecycleAdminMixin
from .admin_matches import (
    ChangeSetAdmin,
    MatchAdmin,
    MatchSlotInline,
    RoundAdmin,
    StageAdmin,
    StageDrawAdmin,
    StageEntryAdmin,
)
from .admin_results import (
    RowChanged,
    check_match_row,
    load_match,
    match_rows,
    ready_match_ids,
    record_match_row,
    recorded_match_row,
)
from .admin_shared import (
    ImmutableInline,
    ReadOnlyCompetitionAdmin,
    _action_response,
    _selected_stage,
    _stage_action_url,
)
from .admin_swiss_ties import SwissAndTiesAdminMixin
from .admin_tft import TftAdminMixin
from .admin_workspace import grand_final_policy_label, workspace_url
from .admin_workspace_context import build_workspace_context
from .commands import (
    configure_elimination,
    create_competition,
    publish_draw,
    save_elimination_draw,
    select_entrants,
)
from .forms import (
    CompetitionSetupForm,
    DrawForm,
    EntrantSelectionForm,
    GroupDrawForm,
    NewCompetitionForm,
    NextStageDrawForm,
    ResultRowForm,
    RevisionForm,
)
from .handoff_commands import generate_next_stage_draw
from .models import (
    Competition,
    CompetitionEntrant,
    Match,
    MatchSlot,
    Stage,
)
from .round_robin_commands import configure_round_robin, save_round_robin_draw
from .stage_commands import (
    _configured_incoming_count,
    set_stage_advancement,
    set_stage_groups,
)
from .status import bracket_state
from .swiss_commands import configure_swiss, save_swiss_draw
from .tft_commands import (
    TFT_WORKING_COUNTS,
    configure_tft,
    save_tft_draw,
    tft_count_warning,
    tft_points_warning,
)

__all__ = [
    "ChangeSetAdmin",
    "CompetitionAdmin",
    "CompetitionEntrantInline",
    "ImmutableInline",
    "MatchAdmin",
    "MatchSlotInline",
    "ReadOnlyCompetitionAdmin",
    "RoundAdmin",
    "StageAdmin",
    "StageDrawAdmin",
    "StageEntryAdmin",
    "StageInline",
]


class CompetitionEntrantInline(ImmutableInline, TabularInline):
    model = CompetitionEntrant
    readonly_fields = ("registration", "display_name", "display_tag", "status")


class StageInline(ImmutableInline, TabularInline):
    model = Stage
    readonly_fields = (
        "sequence",
        "name",
        "format",
        "series_mode",
        "default_series_length",
        "status",
        "champion",
        "published_at",
        "completed_at",
    )


@admin.register(Competition)
class CompetitionAdmin(
    TftAdminMixin,
    SwissAndTiesAdminMixin,
    LifecycleAdminMixin,
    OrganizerStaffAdmin,
):
    list_display = ("competition_name", "stage_status", "updated_at")
    search_fields = (
        "tournament_game__tournament__name",
        "tournament_game__game__name",
    )
    list_select_related = ("tournament_game__tournament", "tournament_game__game")
    readonly_fields = (
        "tournament_game",
        "revision",
        "matches_link",
        "changes_link",
        "created_at",
        "updated_at",
    )
    fields = readonly_fields
    inlines = (CompetitionEntrantInline, StageInline)
    actions_detail = (
        "configure_detail",
        "entrants_detail",
        "draw_detail",
        "publish_detail",
    )

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("stages")

    def has_add_permission(self, request):
        return super().has_add_permission(request)

    def add_view(self, request, form_url="", extra_context=None):
        require_organizer(request.user, "competitions.add_competition")
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        form = NewCompetitionForm(request.POST if request.method == "POST" else None)
        if request.method == "POST" and form.is_valid():
            try:
                competition = create_competition(
                    actor=request.user,
                    tournament_game_id=form.cleaned_data["tournament_game"].pk,
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                return HttpResponseRedirect(workspace_url(competition.pk))
        return _action_response(
            request,
            title="Create competition",
            form=form,
            opts=self.model._meta,
            change_url=reverse("admin:competitions_competition_changelist"),
            extra={
                "description": "Choose a division, then set up its bracket.",
                "submit_label": "Continue to setup",
            },
        )

    def change_view(self, request, object_id, form_url="", extra_context=None):
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        competition = self.get_object(request, object_id)
        if competition is None:
            raise Http404
        if not self.has_view_or_change_permission(request, competition):
            raise PermissionDenied
        context = build_workspace_context(
            request,
            competition,
            has_competition_change=self.has_change_permission(request, competition),
            can_view_matches=admin.site.get_model_admin(Match).has_view_permission(
                request
            ),
            opts=self.model._meta,
        )
        return TemplateResponse(
            request,
            "admin/competitions/workspace.html",
            {**self.admin_site.each_context(request), **context},
        )

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(
        description="Competition", ordering="tournament_game__tournament__name"
    )
    def competition_name(self, obj):
        return (
            f"{obj.tournament_game.tournament.name} · {obj.tournament_game.game.name}"
        )

    @admin.display(description="Stage status")
    def stage_status(self, obj):
        return bracket_state(obj)

    @admin.display(description="Matches")
    def matches_link(self, obj):
        return format_html(
            '<a href="{}">Open matches</a>',
            reverse("admin:competitions_match_changelist")
            + f"?round__draw__stage__competition__id__exact={obj.pk}",
        )

    @admin.display(description="Changes")
    def changes_link(self, obj):
        return format_html(
            '<a href="{}">Open Changes</a>',
            reverse("admin:competitions_changeset_changelist")
            + f"?competition__id__exact={obj.pk}",
        )

    def stage_rules_view(self, request, competition_id, stage_id):
        competition, stage = self._plan_stage(request, competition_id, stage_id)
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        return HttpResponseRedirect(
            _stage_action_url(
                reverse(
                    "admin:competitions_competition_configure_detail",
                    args=[competition.pk],
                ),
                stage.pk,
            )
        )

    def stage_generate_view(self, request, competition_id, stage_id):
        competition, stage = self._plan_stage(request, competition_id, stage_id)
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        form = NextStageDrawForm(
            request.POST if request.method == "POST" else None,
            initial={"expected_revision": competition.revision},
        )
        if request.method == "POST" and form.is_valid():
            try:
                generate_next_stage_draw(
                    actor=request.user, stage_id=stage.pk, **form.cleaned_data
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                return HttpResponseRedirect(
                    workspace_url(competition.pk, "bracket", stage_id=stage.pk)
                )
        return _action_response(
            request,
            title="Generate next stage draw",
            form=form,
            opts=self.model._meta,
            change_url=workspace_url(competition.pk, "bracket", stage_id=stage.pk),
            extra={
                "description": "Finish all required previous-stage play and qualification cutoffs. Save one unrestricted random draw, review it, then publish separately.",
                "submit_label": "Generate and preview draw",
            },
        )

    def results_match_save_view(self, request, competition_id, match_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        require_organizer(request.user, "competitions.change_match")
        match = get_object_or_404(
            Match.objects.select_related("round__draw__stage"),
            pk=match_id,
            round__draw__stage__competition_id=competition_id,
        )
        draw = match.round.draw
        before = ready_match_ids(draw)
        form = ResultRowForm(request.POST)
        if not form.is_valid():
            errors = [e for field in form.errors.values() for e in field]
            shown = form.cleaned_data
            if {"entry_one", "entry_two", "series_length"} <= shown.keys():
                # A changed pairing outranks typing errors: the organizer must look again.
                try:
                    check_match_row(
                        actor=request.user,
                        match_id=match.pk,
                        entry_ids=(shown["entry_one"], shown["entry_two"]),
                        series_length=shown["series_length"],
                    )
                except RowChanged as changed:
                    errors = changed.messages
            return self._results_match_row(request, draw, match.pk, errors)
        data = form.cleaned_data
        try:
            record_match_row(
                actor=request.user,
                match_id=match.pk,
                entry_ids=(data["entry_one"], data["entry_two"]),
                series_length=data["series_length"],
                outcome=data["outcome"],
                side_one_score=data["side_one_score"],
                side_two_score=data["side_two_score"],
                winner_position=data["winner_position"],
            )
        except (PermissionDenied, ValidationError) as error:
            messages_ = (
                [str(error)] if isinstance(error, PermissionDenied) else error.messages
            )
            return self._results_match_row(request, draw, match.pk, messages_)
        return self._results_saved(
            request,
            draw,
            match_id=match.pk,
            recorded=recorded_match_row(load_match(match.pk), request.user),
            new_rows=match_rows(
                draw, request.user, only=ready_match_ids(draw) - before
            ),
        )

    def _results_match_row(self, request, draw, match_id, errors):
        """Re-render a row from the database, keeping what the organizer typed."""
        rows = match_rows(draw, request.user, only={match_id})
        if rows:
            return TemplateResponse(
                request,
                "admin/competitions/results/match_row.html",
                {"row": rows[0], "typed": request.POST, "errors": errors},
            )
        match = load_match(match_id)
        return self._results_saved(
            request,
            draw,
            match_id=match_id,
            recorded=recorded_match_row(match, request.user)
            if match.status == Match.Status.FINAL
            else None,
            errors=errors,
            note=False,
        )

    def get_urls(self):
        return [
            path(
                "<int:competition_id>/entrant/<int:entrant_id>/transition/",
                self.admin_site.admin_view(self.entrant_transition_view),
                name="competitions_entrant_transition",
            ),
            path(
                "<int:competition_id>/stage/<int:stage_id>/end/",
                self.admin_site.admin_view(self.competition_end_view),
                name="competitions_competition_end",
            ),
            path(
                "<int:competition_id>/reopen/",
                self.admin_site.admin_view(self.competition_reopen_view),
                name="competitions_competition_reopen",
            ),
            path(
                "<int:competition_id>/stage/<int:stage_id>/swiss/generate/",
                self.admin_site.admin_view(self.swiss_generate_view),
                name="competitions_swiss_generate",
            ),
            path(
                "<int:competition_id>/stage/<int:stage_id>/swiss/publish/",
                self.admin_site.admin_view(self.swiss_publish_view),
                name="competitions_swiss_publish",
            ),
            path(
                "<int:competition_id>/stage/<int:stage_id>/swiss/rematch/",
                self.admin_site.admin_view(self.swiss_rematch_view),
                name="competitions_swiss_rematch",
            ),
            path(
                "<int:competition_id>/stage/<int:stage_id>/tft/generate/",
                self.admin_site.admin_view(self.tft_rotation_generate_view),
                name="competitions_tft_rotation_generate",
            ),
            path(
                "<int:competition_id>/stage/<int:stage_id>/tft/publish/",
                self.admin_site.admin_view(self.tft_rotation_publish_view),
                name="competitions_tft_rotation_publish",
            ),
            path(
                "<int:competition_id>/results/match/<int:match_id>/",
                self.admin_site.admin_view(self.results_match_save_view),
                name="competitions_results_match_save",
            ),
            path(
                "<int:competition_id>/results/tft/<int:game_id>/",
                self.admin_site.admin_view(self.results_tft_save_view),
                name="competitions_results_tft_save",
            ),
            path(
                "<int:competition_id>/tft/game/<int:game_id>/record/",
                self.admin_site.admin_view(self.tft_game_record_view),
                name="competitions_tft_game_record",
            ),
            path(
                "<int:competition_id>/tft/game/<int:game_id>/correct/",
                self.admin_site.admin_view(self.tft_game_correct_view),
                name="competitions_tft_game_correct",
            ),
            path(
                "<int:competition_id>/tft/lobby/<int:lobby_id>/move/",
                self.admin_site.admin_view(self.tft_move_view),
                name="competitions_tft_move",
            ),
            path(
                "<int:competition_id>/stage/<int:stage_id>/rules/",
                self.admin_site.admin_view(self.stage_rules_view),
                name="competitions_stage_rules",
            ),
            path(
                "<int:competition_id>/stage/<int:stage_id>/generate/",
                self.admin_site.admin_view(self.stage_generate_view),
                name="competitions_stage_generate",
            ),
            path(
                "<int:competition_id>/stage/<int:stage_id>/remove/",
                self.admin_site.admin_view(self.stage_remove_view),
                name="competitions_stage_remove",
            ),
            path(
                "<int:competition_id>/stages/order/",
                self.admin_site.admin_view(self.stages_order_view),
                name="competitions_stages_order",
            ),
            path(
                "draw/<int:draw_id>/tie/preview/",
                self.admin_site.admin_view(self.draw_tie_preview_view),
                name="competitions_draw_tie_preview",
            ),
            path(
                "draw/<int:draw_id>/tie/confirm/",
                self.admin_site.admin_view(self.draw_tie_confirm_view),
                name="competitions_draw_tie_confirm",
            ),
            path(
                "group/<int:group_id>/tie/preview/",
                self.admin_site.admin_view(self.group_tie_preview_view),
                name="competitions_group_tie_preview",
            ),
            path(
                "group/<int:group_id>/tie/confirm/",
                self.admin_site.admin_view(self.group_tie_confirm_view),
                name="competitions_group_tie_confirm",
            ),
            path(
                "create/<int:division_id>/",
                self.admin_site.admin_view(self.create_view),
                name="competitions_competition_create_for_division",
            ),
        ] + super().get_urls()

    def create_view(self, request, division_id):
        require_organizer(request.user, "competitions.add_competition")
        division = get_object_or_404(
            TournamentGame.objects.select_related("tournament", "game"), pk=division_id
        )
        existing = Competition.objects.filter(tournament_game_id=division_id).first()
        if existing:
            return HttpResponseRedirect(
                reverse("admin:competitions_competition_change", args=[existing.pk])
            )
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        form = forms.Form(request.POST if request.method == "POST" else None)
        if request.method == "POST" and form.is_valid():
            try:
                competition = create_competition(
                    actor=request.user, tournament_game_id=division_id
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                self.message_user(request, "Competition created.", messages.SUCCESS)
                return HttpResponseRedirect(
                    reverse(
                        "admin:competitions_competition_change", args=[competition.pk]
                    )
                )
        return _action_response(
            request,
            title="Create competition",
            form=form,
            opts=self.model._meta,
            change_url=reverse(
                "admin:tournaments_tournamentgame_change", args=[division_id]
            ),
            extra={
                "description": f"Set up a bracket for {division.tournament.name} · {division.game.name}.",
                "submit_label": "Continue to setup",
            },
        )

    @action(permissions=["change"], description="Stage setup")
    def configure_detail(self, request, object_id):
        competition = self.get_object(request, object_id)
        stage = _selected_stage(request, competition) if competition else None
        if request.GET.get("sequence"):
            stage = None
        initial = (
            {
                "stage_sequence": stage.sequence,
                "name": stage.name,
                "format": stage.format,
                "grand_final_policy": stage.grand_final_policy,
                "default_series_length": stage.default_series_length,
                "series_mode": stage.series_mode,
                "meetings": stage.round_robin_meetings,
                "win_points": stage.win_points,
                "draw_points": stage.draw_points,
                "loss_points": stage.loss_points,
                "advancement_count": stage.advancement_count,
                "round_policy": "CUSTOM"
                if stage.swiss_round_count is not None
                else "AUTOMATIC",
                "round_count": stage.swiss_round_count,
                "win_target": stage.swiss_win_target,
                "loss_limit": stage.swiss_loss_limit,
                **{
                    f"tiebreak_{i}": stage.tiebreaks[i - 1]
                    if i <= len(stage.tiebreaks)
                    else ""
                    for i in range(1, 5)
                },
            }
            if stage
            else {"stage_sequence": request.GET.get("sequence", 1)}
        )
        if stage and stage.format == Stage.Format.TFT:
            initial.update(
                tft_game_count=stage.tft_game_count,
                tft_reseed_interval=stage.tft_reseed_interval,
                tft_placement_method=stage.tft_placement_method,
                tft_points=", ".join(str(p) for p in stage.tft_points),
                tft_advancement_mode=stage.tft_advancement_mode,
                tft_tiebreak_preset=stage.tft_tiebreak_preset,
                tft_carry_points=stage.tft_carry_points,
                tft_checkmate_threshold=stage.tft_checkmate_threshold,
            )
        raw_sequence = str(initial["stage_sequence"])
        sequence = int(raw_sequence) if raw_sequence.isdecimal() else 1
        incoming = (
            _configured_incoming_count(competition, sequence) or None
            if competition
            else None
        )
        return self._competition_form_view(
            request,
            object_id,
            title="Stage setup",
            form_class=CompetitionSetupForm,
            form_kwargs={
                "initial": initial,
                "incoming_count": incoming,
                "individual": competition.tournament_game.is_individual
                if competition
                else False,
                "is_final": not competition.stages.filter(
                    sequence__gt=sequence
                ).exists()
                if competition
                else True,
                "group_plans": list(stage.group_plans.all()) if stage else [],
            },
            command=lambda item, expected_revision, data: self._save_setup(
                request, item, expected_revision, data
            ),
            description=" ".join(
                filter(
                    None, (tft_count_warning(competition), tft_points_warning(stage))
                )
            )
            if stage and stage.format == Stage.Format.TFT
            else None,
        )

    @transaction.atomic
    def _save_setup(self, request, competition, expected_revision, data):
        if data["format"] == Stage.Format.TFT:
            return configure_tft(
                actor=request.user,
                competition_id=competition.pk,
                expected_revision=expected_revision,
                stage_sequence=data["stage_sequence"] or 1,
                name=data["name"],
                game_count=data["tft_game_count"],
                reseed_interval=data["tft_reseed_interval"],
                placement_method=data["tft_placement_method"],
                points=data["tft_points"],
                advancement_mode=data["tft_advancement_mode"],
                advancement_count=data["advancement_count"],
                tiebreak_preset=data["tft_tiebreak_preset"],
                carry_points=data["tft_carry_points"],
                checkmate_threshold=data["tft_checkmate_threshold"],
            )
        if data["format"] in (Stage.Format.SWISS_FIXED, Stage.Format.SWISS_THRESHOLD):
            command = configure_swiss
            fields = (
                "name",
                "format",
                "series_mode",
                "default_series_length",
                "round_count",
                "win_target",
                "loss_limit",
                "advancement_count",
                "win_points",
                "draw_points",
                "loss_points",
                "tiebreaks",
            )
        elif data["format"] == "ROUND_ROBIN":
            command = configure_round_robin
            fields = (
                "name",
                "meetings",
                "series_mode",
                "default_series_length",
                "win_points",
                "draw_points",
                "loss_points",
                "tiebreaks",
            )
        else:
            command = configure_elimination
            fields = ("name", "format", "grand_final_policy", "default_series_length")
        stage = command(
            actor=request.user,
            competition_id=competition.pk,
            expected_revision=expected_revision,
            stage_sequence=data["stage_sequence"] or 1,
            **{key: data[key] for key in fields},
        )
        competition.refresh_from_db(fields=("revision",))
        if data["format"] == "ROUND_ROBIN":
            saved = list(
                stage.group_plans.values_list("name", "size", "qualifying_places")
            )
            if saved != data["group_specs"]:
                set_stage_groups(
                    actor=request.user,
                    stage_id=stage.pk,
                    expected_revision=competition.revision,
                    group_specs=data["group_specs"],
                )
        elif (
            data["format"]
            not in (Stage.Format.SWISS_FIXED, Stage.Format.SWISS_THRESHOLD)
            and stage.advancement_count != data["advancement_count"]
        ):
            set_stage_advancement(
                actor=request.user,
                stage_id=stage.pk,
                expected_revision=competition.revision,
                advancement_count=data["advancement_count"],
            )
        return stage

    @action(permissions=["change"], description="Select approved entrants")
    def entrants_detail(self, request, object_id):
        competition = self.get_object(request, object_id)
        if competition is None:
            raise Http404
        initial = {
            "registrations": competition.entrants.filter(is_selected=True).values_list(
                "registration_id", flat=True
            )
        }
        return self._competition_form_view(
            request,
            object_id,
            title="Select approved entrants",
            form_class=EntrantSelectionForm,
            form_kwargs={"competition": competition, "initial": initial},
            description=TFT_WORKING_COUNTS
            if competition.stages.filter(sequence=1, format=Stage.Format.TFT).exists()
            else None,
            command=lambda item, expected_revision, data: select_entrants(
                actor=request.user,
                competition_id=item.pk,
                expected_revision=expected_revision,
                registration_ids=[value.pk for value in data["registrations"]],
            ),
        )

    @action(permissions=["change"], description="Seed or randomize draw")
    def draw_detail(self, request, object_id):
        competition = self.get_object(request, object_id)
        if competition is None:
            raise Http404
        stage = _selected_stage(request, competition)
        if stage and stage.sequence > 1:
            return self.stage_generate_view(request, competition.pk, stage.pk)
        if stage and stage.format == Stage.Format.TFT:
            return self._competition_form_view(
                request,
                object_id,
                title="Save bracket draw",
                form_class=RevisionForm,
                stage=stage,
                description="Entrants are shuffled once at random into rotation 1 lobbies. Review the saved lobbies, then publish separately.",
                command=lambda item, expected_revision, data: save_tft_draw(
                    actor=request.user,
                    competition_id=item.pk,
                    expected_revision=expected_revision,
                    stage_id=stage.pk,
                ),
            )
        is_round_robin = stage and stage.format == "ROUND_ROBIN"
        is_swiss = stage and stage.format in (
            Stage.Format.SWISS_FIXED,
            Stage.Format.SWISS_THRESHOLD,
        )
        command = (
            save_round_robin_draw
            if is_round_robin
            else save_swiss_draw
            if is_swiss
            else save_elimination_draw
        )
        fields = (
            ("group_specs", "ordered_entrant_ids", "memberships", "randomize")
            if is_round_robin
            else ("entrant_order", "randomize")
        )
        return self._competition_form_view(
            request,
            object_id,
            title="Save bracket draw",
            form_class=GroupDrawForm if is_round_robin else DrawForm,
            form_kwargs={"competition": competition},
            command=lambda item, expected_revision, data: command(
                actor=request.user,
                competition_id=item.pk,
                expected_revision=expected_revision,
                **(
                    {
                        "ordered_entrant_ids": data.get("entrant_order"),
                        "randomized": data["randomize"],
                        "stage_id": stage.pk,
                    }
                    if is_swiss
                    else {key: data.get(key) for key in fields}
                ),
            ),
        )

    @action(permissions=["change"], description="Publish saved draw")
    def publish_detail(self, request, object_id):
        competition = self.get_object(request, object_id)
        stage = _selected_stage(request, competition) if competition else None
        policy = grand_final_policy_label(stage)
        return self._competition_form_view(
            request,
            object_id,
            title="Publish saved draw",
            form_class=RevisionForm,
            command=lambda item, expected_revision, data: publish_draw(
                actor=request.user,
                competition_id=item.pk,
                expected_revision=expected_revision,
                stage_id=stage.pk if stage else None,
            ),
            description=(
                f"{competition.tournament_game.tournament.name} · "
                f"{competition.tournament_game.game.name} · "
                f"{stage.get_format_display()}"
                + (f" · Grand final policy: {policy}" if policy else "")
                + " · First publication locks the whole stage plan: order, formats, group sizes and advancement rules."
                if competition and stage
                else None
            ),
        )


for model in (CompetitionEntrant, MatchSlot):
    admin.site.register(model, ReadOnlyCompetitionAdmin)
