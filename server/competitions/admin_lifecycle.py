from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import get_object_or_404

from config.organizers import require_organizer

from .admin_shared import CompetitionAdminMixinBase, _action_response
from .admin_workspace import lifecycle_display, workspace_url
from .forms import (
    CompetitionEndForm,
    EntrantTransitionForm,
    LifecycleConfirmationForm,
    RevisionForm,
    StageOrderForm,
)
from .lifecycle_commands import (
    apply_competition_end,
    apply_competition_reopen,
    apply_entrant_transition,
    preview_competition_end,
    preview_competition_reopen,
    preview_entrant_transition,
    review_lifecycle_preview,
)
from .models import Competition
from .stage_commands import remove_stage, reorder_stages


class LifecycleAdminMixin(CompetitionAdminMixinBase):
    def stage_remove_view(self, request, competition_id, stage_id):
        _competition, stage = self._plan_stage(request, competition_id, stage_id)
        return self._competition_form_view(
            request,
            competition_id,
            title=f"Remove unused stage: {stage.name}",
            form_class=RevisionForm,
            stage=stage,
            command=lambda item, revision, data: remove_stage(
                actor=request.user, stage_id=stage.pk, expected_revision=revision
            ),
        )

    def stages_order_view(self, request, competition_id):
        require_organizer(request.user, "competitions.change_competition")
        competition = get_object_or_404(Competition, pk=competition_id)
        return self._competition_form_view(
            request,
            competition_id,
            title="Reorder stages",
            form_class=StageOrderForm,
            form_kwargs={"competition": competition},
            command=lambda item, revision, data: reorder_stages(
                actor=request.user,
                competition_id=item.pk,
                expected_revision=revision,
                stage_ids=data["stage_ids"],
            ),
        )

    def entrant_transition_view(self, request, competition_id, entrant_id):
        require_organizer(request.user, "competitions.change_competition")
        competition = get_object_or_404(Competition, pk=competition_id)
        entrant = get_object_or_404(competition.entrants, pk=entrant_id)
        return self._lifecycle_view(
            request, competition, "entrant_transition", entrant=entrant
        )

    def competition_end_view(self, request, competition_id, stage_id):
        require_organizer(request.user, "competitions.change_competition")
        competition = get_object_or_404(Competition, pk=competition_id)
        stage = get_object_or_404(competition.stages, pk=stage_id)
        return self._lifecycle_view(
            request, competition, "competition_end", stage=stage
        )

    def competition_reopen_view(self, request, competition_id):
        require_organizer(request.user, "competitions.change_competition")
        require_organizer(request.user, "competitions.change_match")
        competition = get_object_or_404(Competition, pk=competition_id)
        return self._lifecycle_view(request, competition, "competition_reopen")

    def _lifecycle_view(self, request, competition, kind, *, entrant=None, stage=None):
        require_organizer(request.user, "competitions.change_competition")
        if kind == "competition_reopen":
            require_organizer(request.user, "competitions.change_match")
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        titles = {
            "entrant_transition": "Change entrant availability",
            "competition_end": "End competition",
            "competition_reopen": "Reopen competition",
        }
        title = titles[kind]
        token = request.POST.get("token") if request.method == "POST" else None
        impact = None
        form_class = (
            EntrantTransitionForm
            if entrant
            else CompetitionEndForm
            if stage
            else RevisionForm
        )
        form = form_class(
            request.POST if request.method == "POST" else None,
            initial={
                "expected_revision": competition.revision,
                **({"status": entrant.status} if entrant else {}),
            },
        )
        if token:
            try:
                impact = review_lifecycle_preview(actor=request.user, token=token)
                if (
                    impact["kind"]
                    not in (
                        {
                            "entrant_withdrawn",
                            "entrant_disqualified",
                            "entrant_restored",
                            "entrant_status_changed",
                        }
                        if entrant
                        else {"competition_ended"}
                        if stage
                        else {"competition_reopened"}
                    )
                    or impact["competition_id"] != competition.pk
                    or (entrant and impact.get("entrant_id") != entrant.pk)
                    or (stage and impact.get("stage_id") != stage.pk)
                ):
                    raise ValidationError(
                        "This preview belongs to a different operation or subject."
                    )
            except (PermissionDenied, ValidationError) as error:
                impact = None
                form = LifecycleConfirmationForm(request.POST)
                form.add_error(None, error)
            else:
                form = LifecycleConfirmationForm(request.POST, impact=impact)
                if form.is_valid():
                    data = form.cleaned_data
                    try:
                        common = {
                            "actor": request.user,
                            "token": token,
                            "internal_reason": data["internal_reason"],
                            "confirm_resets": data.get("confirm_resets", False),
                        }
                        if entrant:
                            apply_entrant_transition(
                                **common,
                                confirm_live_forfeits=data.get(
                                    "confirm_live_forfeits", False
                                ),
                            )
                        elif stage:
                            apply_competition_end(**common)
                        else:
                            apply_competition_reopen(**common)
                    except (PermissionDenied, ValidationError) as error:
                        form.add_error(None, error)
                    else:
                        self.message_user(
                            request, f"{title} completed.", messages.SUCCESS
                        )
                        return HttpResponseRedirect(
                            workspace_url(
                                competition.pk, "entrants" if entrant else None
                            )
                        )
        elif request.method == "POST" and form.is_valid():
            try:
                common = {
                    "actor": request.user,
                    "expected_revision": form.cleaned_data["expected_revision"],
                }
                if entrant:
                    impact = preview_entrant_transition(
                        **common,
                        entrant_id=entrant.pk,
                        status=form.cleaned_data["status"],
                    )
                elif stage:
                    impact = preview_competition_end(
                        **common,
                        stage_id=stage.pk,
                        award_sole_survivor=form.cleaned_data["award_sole_survivor"],
                    )
                else:
                    impact = preview_competition_reopen(
                        **common, competition_id=competition.pk
                    )
            except (PermissionDenied, ValidationError) as error:
                form.add_error(None, error)
            else:
                token = impact["token"]
                form = LifecycleConfirmationForm(impact=impact)
        return _action_response(
            request,
            title=title,
            form=form,
            opts=self.model._meta,
            change_url=workspace_url(competition.pk),
            extra={
                "workspace_url": workspace_url(competition.pk),
                "token": token,
                "description": f"{entrant.display_name} · Current status: {entrant.get_status_display()}"
                if entrant
                else "Reopening keeps retired fixtures historical. Generate fresh replacement previews and explicitly publish them."
                if kind == "competition_reopen"
                else "End only when the locked continuation is impossible. Source results remain recorded.",
                "lifecycle_impact": impact,
                "lifecycle_display": lifecycle_display(
                    impact, competition, request.user
                )
                if impact
                else None,
                "submit_label": "Confirm lifecycle change"
                if impact
                else "Preview impact",
            },
        )
