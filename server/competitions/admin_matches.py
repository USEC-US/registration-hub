from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Prefetch
from django.http import Http404, HttpResponseNotAllowed, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from unfold.admin import TabularInline
from unfold.decorators import action

from config.organizers import is_organizer_staff

from .admin_shared import (
    ImmutableInline,
    ReadOnlyCompetitionAdmin,
    _action_response,
    _stage_context_id,
)
from .admin_workspace import match_card, workspace_url
from .commands import (
    apply_correction,
    finalize_match,
    preview_correction,
    review_correction_preview,
    save_match_progress,
    schedule_match,
    set_match_series_length,
    set_round_series_length,
    start_match,
)
from .forms import (
    CorrectionReasonForm,
    ProgressForm,
    ResultForm,
    RevisionForm,
    ScheduleForm,
    SeriesLengthForm,
)
from .models import (
    ChangeSet,
    Match,
    MatchSlot,
    Round,
    Stage,
    StageDraw,
    StageEntry,
)


@admin.register(Stage)
class StageAdmin(ReadOnlyCompetitionAdmin):
    list_display = ("name", "competition", "format", "status", "published_at")
    list_filter = ("format", "status")


@admin.register(StageDraw)
class StageDrawAdmin(ReadOnlyCompetitionAdmin):
    list_display = ("stage", "version", "state", "randomized", "published_at")
    list_filter = ("state", "randomized")


@admin.register(StageEntry)
class StageEntryAdmin(ReadOnlyCompetitionAdmin):
    list_display = ("draw", "seed", "entrant")


@admin.register(Round)
class RoundAdmin(ReadOnlyCompetitionAdmin):
    list_display = ("draw", "number", "section", "series_length_override")
    actions_detail = ("series_detail",)

    def has_operate_permission(self, request, obj=None):
        return is_organizer_staff(request.user) and request.user.has_perm(
            "competitions.change_match"
        )

    def get_actions_detail(self, request, object_id):
        round_ = self.get_object(request, object_id)
        if (
            round_ is None
            or round_.draw.stage.competition.ended_at
            or round_.state == Round.State.SUPERSEDED
            or round_.draw.state == StageDraw.State.SUPERSEDED
        ):
            return []
        return super().get_actions_detail(request, object_id)

    @action(permissions=["operate"], description="Set series length")
    def series_detail(self, request, object_id):
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        round_ = self.get_object(request, object_id)
        if round_ is None:
            raise Http404
        form = SeriesLengthForm(
            request.POST if request.method == "POST" else None,
            initial={
                "series_length": round_.series_length_override,
                "expected_revision": round_.draw.stage.competition.revision,
            },
            mode=round_.series_mode_override or round_.draw.stage.series_mode,
        )
        if request.method == "POST" and form.is_valid():
            try:
                set_round_series_length(
                    actor=request.user,
                    round_id=round_.pk,
                    expected_revision=form.cleaned_data["expected_revision"],
                    series_length=form.cleaned_data["series_length"],
                )
            except (PermissionDenied, ValidationError) as error:
                form.add_error(None, error)
            else:
                self.message_user(
                    request, "Set round series length completed.", messages.SUCCESS
                )
                return HttpResponseRedirect(
                    workspace_url(
                        round_.draw.stage.competition_id,
                        "bracket",
                        stage_id=_stage_context_id(request, round_.draw.stage),
                    )
                )
        return _action_response(
            request,
            title="Set round series length",
            form=form,
            opts=self.model._meta,
            change_url=workspace_url(
                round_.draw.stage.competition_id,
                "bracket",
                stage_id=_stage_context_id(request, round_.draw.stage),
            ),
            extra={
                "workspace_url": workspace_url(
                    round_.draw.stage.competition_id,
                    stage_id=_stage_context_id(request, round_.draw.stage),
                ),
                "description": f"Round {round_.number}",
                "submit_label": "Save series length",
            },
        )


class MatchSlotInline(ImmutableInline, TabularInline):
    model = MatchSlot
    fk_name = "match"
    readonly_fields = (
        "position",
        "entry",
        "source_match",
        "is_empty",
        "is_resolved",
        "resolved_entry",
    )


@admin.register(Match)
class MatchAdmin(ReadOnlyCompetitionAdmin):
    list_display = (
        "code",
        "stage_name",
        "round_number",
        "status",
        "scheduled_at",
        "winner",
    )
    list_filter = ("status", "round__draw__stage")
    search_fields = ("code",)
    inlines = (MatchSlotInline,)
    actions_detail = (
        "schedule_detail",
        "series_detail",
        "start_detail",
        "progress_detail",
        "finalize_detail",
        "correct_detail",
    )

    @admin.display(description="Stage")
    def stage_name(self, obj):
        return obj.round.draw.stage.name

    @admin.display(description="Round")
    def round_number(self, obj):
        return obj.round.number

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related(
                "round__draw__stage__competition__tournament_game__tournament",
                "round__draw__stage__competition__tournament_game__game",
                "winner__entrant",
            )
            .prefetch_related(
                Prefetch(
                    "slots",
                    queryset=MatchSlot.objects.select_related(
                        "resolved_entry__entrant", "entry__entrant", "source_match"
                    ),
                )
            )
        )

    def has_correct_permission(self, request, obj=None):
        return self.has_change_permission(request, obj) and request.user.has_perm(
            "competitions.change_competition"
        )

    def _match_context(self, request, match):
        card = match_card(match, request.user)
        actions = (
            self.get_actions_detail(request, str(match.pk))
            if card["can_operate"]
            else []
        )
        return {
            "workspace_url": workspace_url(
                match.round.draw.stage.competition_id,
                "bracket",
                stage_id=_stage_context_id(request, match.round.draw.stage),
            ),
            "bracket_url": workspace_url(
                match.round.draw.stage.competition_id,
                "bracket",
                stage_id=_stage_context_id(request, match.round.draw.stage),
            ),
            "setup_url": workspace_url(
                match.round.draw.stage.competition_id,
                "setup",
                stage_id=_stage_context_id(request, match.round.draw.stage),
            ),
            "match_card": card,
            "match_actions": [
                {
                    "label": item.description,
                    "url": reverse(f"admin:{item.action_name}", args=[match.pk]),
                }
                for item in actions
                if reverse(f"admin:{item.action_name}", args=[match.pk])
                != card["result_url"]
            ],
        }

    def change_view(self, request, object_id, form_url="", extra_context=None):
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        match = self.get_object(request, object_id)
        if match is None:
            raise Http404
        if not self.has_view_or_change_permission(request, match):
            raise PermissionDenied
        context = self._match_context(request, match)
        return TemplateResponse(
            request,
            "admin/competitions/match_detail.html",
            {
                **self.admin_site.each_context(request),
                **context,
                "title": context["match_card"]["title"],
                "opts": self.model._meta,
                "original": match,
                "changes_url": workspace_url(
                    match.round.draw.stage.competition_id,
                    "changes",
                    stage_id=_stage_context_id(request, match.round.draw.stage),
                )
                if request.user.has_perm("competitions.view_changeset")
                else None,
            },
        )

    def get_actions_detail(self, request, object_id):
        actions = super().get_actions_detail(request, object_id)
        match = self.get_object(request, object_id)
        if match is None:
            return []
        if (
            match.round.draw.stage.competition.ended_at
            or match.round.draw.state != StageDraw.State.PUBLISHED
        ):
            return []
        if (
            match.round.tie_resolution_id
            and match.round.tie_resolution.state == "SUPERSEDED"
        ):
            return []
        valid = {
            Match.Status.PENDING: {
                "schedule_detail",
                "series_detail",
                "start_detail",
                "progress_detail",
                "finalize_detail",
            },
            Match.Status.LIVE: {"progress_detail", "finalize_detail"},
            Match.Status.FINAL: {"correct_detail"},
            Match.Status.CONDITIONAL: {"schedule_detail", "series_detail"},
            Match.Status.NOT_REQUIRED: {"schedule_detail", "series_detail"},
        }.get(match.status, set())
        if match.outcome in (Match.Outcome.BYE, Match.Outcome.EMPTY):
            valid.discard("correct_detail")
        slots = list(match.slots.all())
        if len(slots) != 2 or not all(
            slot.is_resolved and slot.resolved_entry_id for slot in slots
        ):
            valid -= {"start_detail", "progress_detail", "finalize_detail"}
        return [item for item in actions if item.method.original_function_name in valid]

    def _match_form_view(
        self, request, object_id, *, title, form_class, command, initial=None
    ):
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        match = self.get_object(request, object_id)
        if match is None:
            raise Http404
        form = form_class(
            request.POST if request.method == "POST" else None,
            **({"match": match} if issubclass(form_class, ProgressForm) else {}),
            **(
                {"mode": match.effective_series_mode}
                if form_class is SeriesLengthForm
                else {}
            ),
            initial={
                **(initial or {}),
                "expected_revision": match.round.draw.stage.competition.revision,
            },
        )
        if request.method == "POST" and form.is_valid():
            try:
                data = form.cleaned_data.copy()
                command(match, data.pop("expected_revision"), data)
            except (PermissionDenied, ValidationError) as error:
                form.add_error(None, error)
            else:
                self.message_user(request, f"{title} completed.", messages.SUCCESS)
                return HttpResponseRedirect(
                    reverse("admin:competitions_match_change", args=[object_id])
                )
        return _action_response(
            request,
            title=title,
            form=form,
            opts=self.model._meta,
            change_url=reverse("admin:competitions_match_change", args=[object_id]),
            extra={
                **self._match_context(request, match),
                "submit_label": "Save result" if form_class is ResultForm else title,
                "description": (
                    f"Fixed {match.effective_series_length} games: final scores total {match.effective_series_length}; equal scores are a draw."
                    if match.effective_series_mode == "FIXED_GAMES"
                    else f"Best of {match.effective_series_length}: first to {(match.effective_series_length + 1) // 2} game wins advances."
                )
                if issubclass(form_class, ProgressForm)
                else "",
            },
        )

    @action(permissions=["change"], description="Schedule match")
    def schedule_detail(self, request, object_id):
        match = self.get_object(request, object_id)
        return self._match_form_view(
            request,
            object_id,
            title="Schedule match",
            form_class=ScheduleForm,
            initial={"scheduled_at": match.scheduled_at} if match else None,
            command=lambda item, expected_revision, data: schedule_match(
                actor=request.user,
                match_id=item.pk,
                expected_revision=expected_revision,
                **data,
            ),
        )

    @action(permissions=["change"], description="Set series length")
    def series_detail(self, request, object_id):
        match = self.get_object(request, object_id)
        return self._match_form_view(
            request,
            object_id,
            title="Set match series length",
            form_class=SeriesLengthForm,
            initial={"series_length": match.series_length_override} if match else None,
            command=lambda item, expected_revision, data: set_match_series_length(
                actor=request.user,
                match_id=item.pk,
                expected_revision=expected_revision,
                **data,
            ),
        )

    @action(permissions=["change"], description="Start match")
    def start_detail(self, request, object_id):
        return self._match_form_view(
            request,
            object_id,
            title="Start match",
            form_class=RevisionForm,
            command=lambda item, expected_revision, data: start_match(
                actor=request.user,
                match_id=item.pk,
                expected_revision=expected_revision,
            ),
        )

    @action(permissions=["change"], description="Save live score")
    def progress_detail(self, request, object_id):
        match = self.get_object(request, object_id)
        return self._match_form_view(
            request,
            object_id,
            title="Save live score",
            form_class=ProgressForm,
            initial=(
                {
                    "side_one_score": match.side_one_score,
                    "side_two_score": match.side_two_score,
                }
                if match
                else None
            ),
            command=lambda item, expected_revision, data: save_match_progress(
                actor=request.user,
                match_id=item.pk,
                expected_revision=expected_revision,
                **data,
            ),
        )

    @action(permissions=["change"], description="Enter result")
    def finalize_detail(self, request, object_id):
        return self._match_form_view(
            request,
            object_id,
            title="Enter result",
            form_class=ResultForm,
            command=lambda item, expected_revision, data: finalize_match(
                actor=request.user,
                match_id=item.pk,
                expected_revision=expected_revision,
                **data,
            ),
        )

    @action(permissions=["correct"], description="Correct result")
    def correct_detail(self, request, object_id):
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        match = self.get_object(request, object_id)
        if match is None:
            raise Http404
        if request.method == "POST" and request.POST.get("token"):
            reason_form = CorrectionReasonForm(request.POST)
            impact = None
            if reason_form.is_valid():
                try:
                    apply_correction(
                        actor=request.user,
                        token=request.POST["token"],
                        internal_reason=reason_form.cleaned_data["internal_reason"],
                        expected_match_id=match.pk,
                    )
                except (PermissionDenied, ValidationError) as error:
                    reason_form.add_error(None, error)
                else:
                    self.message_user(request, "Correction applied.", messages.SUCCESS)
                    return HttpResponseRedirect(
                        reverse("admin:competitions_match_change", args=[object_id])
                    )
            try:
                impact = review_correction_preview(
                    actor=request.user,
                    token=request.POST["token"],
                    expected_match_id=match.pk,
                )
            except (PermissionDenied, ValidationError) as error:
                reason_form.add_error(None, error)
            return _action_response(
                request,
                title="Confirm result correction",
                form=reason_form,
                opts=self.model._meta,
                change_url=reverse("admin:competitions_match_change", args=[object_id]),
                extra={
                    **self._match_context(request, match),
                    "impact": impact,
                    "token": request.POST["token"],
                    "submit_label": "Confirm correction and resets",
                },
            )
        result_form = ResultForm(
            request.POST if request.method == "POST" else None,
            match=match,
            initial={
                "outcome": match.outcome,
                "side_one_score": match.side_one_score,
                "side_two_score": match.side_two_score,
                "winner_position": next(
                    (
                        slot.position
                        for slot in match.slots.all()
                        if slot.resolved_entry_id == match.winner_id
                    ),
                    None,
                ),
                "expected_revision": match.round.draw.stage.competition.revision,
            },
        )
        if request.method == "POST" and result_form.is_valid():
            try:
                data = result_form.cleaned_data.copy()
                impact = preview_correction(
                    actor=request.user,
                    match_id=match.pk,
                    expected_revision=data.pop("expected_revision"),
                    **data,
                )
            except (PermissionDenied, ValidationError) as error:
                result_form.add_error(None, error)
            else:
                return _action_response(
                    request,
                    title="Confirm result correction",
                    form=CorrectionReasonForm(),
                    opts=self.model._meta,
                    change_url=reverse(
                        "admin:competitions_match_change", args=[object_id]
                    ),
                    extra={
                        **self._match_context(request, match),
                        "impact": impact,
                        "token": impact["token"],
                        "submit_label": "Confirm correction and resets",
                    },
                )
        return _action_response(
            request,
            title="Preview result correction",
            form=result_form,
            opts=self.model._meta,
            change_url=reverse("admin:competitions_match_change", args=[object_id]),
            extra={
                **self._match_context(request, match),
                "submit_label": "Preview correction",
            },
        )


@admin.register(ChangeSet)
class ChangeSetAdmin(ReadOnlyCompetitionAdmin):
    list_display = ("competition", "revision", "kind", "actor", "created_at")
    list_filter = ("kind", "competition")
    search_fields = ("kind", "actor__email")

    def has_view_permission(self, request, obj=None):
        return is_organizer_staff(request.user) and request.user.has_perm(
            "competitions.view_changeset"
        )

    def has_change_permission(self, request, obj=None):
        return False
