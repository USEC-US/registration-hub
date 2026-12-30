from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse

from config.organizers import require_organizer
from tournaments.admin import OrganizerStaffAdmin

from .admin_results import ready_game_ids, ready_match_ids, results_note
from .admin_workspace import correction_display, workspace_url
from .forms import CompetitionSetupForm, GroupDrawForm
from .models import Competition


def _selected_stage(request, competition):
    if request.GET.get("stage"):
        if not request.GET["stage"].isdecimal():
            raise Http404
        return get_object_or_404(competition.stages, pk=request.GET["stage"])
    return competition.stages.select_related("champion").first()


def _stage_context_id(request, stage):
    return (
        stage.pk
        if stage and (request.GET.get("stage") or stage.competition.stages.count() > 1)
        else None
    )


def _stage_action_url(url, stage_id):
    return f"{url}?stage={stage_id}" if stage_id is not None else url


class ImmutableInline:
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


def _action_response(request, *, title, form, opts, change_url, extra=None):
    extra = extra or {}
    if extra.get("impact"):
        extra["impact_display"] = correction_display(extra["impact"])
    return TemplateResponse(
        request,
        "admin/competitions/action_form.html",
        {
            **admin.site.each_context(request),
            "title": title,
            "form": form,
            "opts": opts,
            "change_url": change_url,
            "submit_label": title,
            **extra,
        },
    )


class ReadOnlyCompetitionAdmin(OrganizerStaffAdmin):
    def get_model_perms(self, request):
        # Keep guarded detail URLs, but navigate through the competition workspace.
        return {}

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        return tuple(field.name for field in self.model._meta.fields)


class CompetitionAdminMixinBase:
    def _plan_stage(self, request, competition_id, stage_id):
        require_organizer(request.user, "competitions.change_competition")
        competition = get_object_or_404(Competition, pk=competition_id)
        stage = get_object_or_404(competition.stages, pk=stage_id)
        return competition, stage

    def _results_saved(
        self,
        request,
        draw,
        *,
        match_id=None,
        game_id=None,
        recorded=None,
        new_rows=(),
        new_blocks=(),
        errors=(),
        note=True,
    ):
        waiting = bool(ready_match_ids(draw) or ready_game_ids(draw))
        return TemplateResponse(
            request,
            "admin/competitions/results/match_saved.html"
            if match_id is not None
            else "admin/competitions/results/tft_saved.html",
            {
                "match_id": match_id,
                "game_id": game_id,
                "recorded": recorded,
                "new_rows": new_rows,
                "new_blocks": new_blocks,
                "errors": errors,
                "results_note": results_note(draw, waiting=waiting) if note else None,
                "bracket_url": workspace_url(
                    draw.stage.competition_id, "bracket", stage_id=draw.stage_id
                ),
            },
        )

    def _competition_form_view(
        self,
        request,
        object_id,
        *,
        title,
        form_class,
        command,
        form_kwargs=None,
        description=None,
        stage=None,
    ):
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        competition = self.get_object(request, object_id)
        if competition is None:
            raise Http404
        stage = stage or _selected_stage(request, competition)
        selected_stage_id = _stage_context_id(request, stage)
        form_kwargs = {**(form_kwargs or {})}
        initial = {
            **(form_kwargs.pop("initial", None) or {}),
            "expected_revision": competition.revision,
        }
        form = form_class(
            request.POST if request.method == "POST" else None,
            initial=initial,
            **form_kwargs,
        )
        if (
            request.method == "POST"
            and not request.POST.get("preview_groups")
            and form.is_valid()
        ):
            try:
                data = form.cleaned_data.copy()
                command(competition, data.pop("expected_revision"), data)
            except (PermissionDenied, ValidationError) as error:
                form.add_error(None, error)
            else:
                self.message_user(request, f"{title} completed.", messages.SUCCESS)
                if (
                    selected_stage_id
                    and not competition.stages.filter(pk=selected_stage_id).exists()
                ):
                    selected_stage_id = None
                return HttpResponseRedirect(
                    workspace_url(competition.pk, stage_id=selected_stage_id)
                )
        return _action_response(
            request,
            title=title,
            form=form,
            opts=self.model._meta,
            change_url=workspace_url(competition.pk, stage_id=selected_stage_id),
            extra={
                "workspace_url": workspace_url(
                    competition.pk, stage_id=selected_stage_id
                ),
                "stage_setup": isinstance(form, CompetitionSetupForm),
                "group_plans": form.display_group_plans
                if isinstance(form, GroupDrawForm)
                else None,
                "description": description
                or f"{competition.tournament_game.tournament.name} · {competition.tournament_game.game.name}",
                "submit_label": {
                    "Stage setup": "Save setup",
                    "Select approved entrants": "Save entrants",
                    "Save bracket draw": "Save and preview bracket",
                    "Publish saved draw": "Publish bracket",
                }.get(title, title),
            },
        )
