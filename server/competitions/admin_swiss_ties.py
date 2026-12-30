from urllib.parse import urlencode

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.urls import reverse

from config.organizers import require_organizer

from .admin_shared import (
    CompetitionAdminMixinBase,
    _action_response,
    _stage_context_id,
)
from .admin_workspace import workspace_url
from .forms import (
    QualificationTieForm,
    RevisionForm,
    SwissRematchForm,
    SwissRoundForm,
    TieReasonForm,
)
from .models import Round, Stage, StageDraw, StageGroup
from .qualification import confirm_qualification_tie, preview_qualification_tie
from .round_robin_commands import TIE_SALT
from .swiss_commands import generate_swiss_round, publish_swiss_round


class SwissAndTiesAdminMixin(CompetitionAdminMixinBase):
    def swiss_generate_view(self, request, competition_id, stage_id):
        return self._swiss_round_view(
            request, competition_id, stage_id, action="generate"
        )

    def swiss_publish_view(self, request, competition_id, stage_id):
        return self._swiss_round_view(
            request, competition_id, stage_id, action="publish"
        )

    def swiss_rematch_view(self, request, competition_id, stage_id):
        return self._swiss_round_view(
            request, competition_id, stage_id, action="rematch"
        )

    def _swiss_round_view(self, request, competition_id, stage_id, *, action):
        competition, stage = self._plan_stage(request, competition_id, stage_id)
        if stage.format not in (Stage.Format.SWISS_FIXED, Stage.Format.SWISS_THRESHOLD):
            raise Http404
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        token = (
            request.POST.get("token", "")
            if request.method == "POST"
            else request.GET.get("token", "")
        )
        intent = None
        if action == "rematch":
            try:
                intent = signing.loads(
                    token, salt="competitions.swiss_rematch", max_age=3600
                )
            except signing.BadSignature as error:
                raise PermissionDenied(
                    "Generate a round without rematches first."
                ) from error
            if (
                intent.get("stage_id") != stage.pk
                or intent.get("revision") != competition.revision
                or intent.get("actor_id") != request.user.pk
            ):
                raise PermissionDenied(
                    "This rematch review expired. Refresh and generate without rematches again."
                )
        form_class = (
            SwissRematchForm
            if action == "rematch"
            else SwissRoundForm
            if action == "generate"
            else RevisionForm
        )
        form = form_class(
            request.POST if request.method == "POST" else None,
            initial={"expected_revision": competition.revision},
        )
        extra = {"token": token if intent else None}
        if request.method == "POST" and form.is_valid():
            try:
                revision = form.cleaned_data["expected_revision"]
                if action == "publish":
                    round_ = Round.objects.filter(
                        draw__stage=stage,
                        draw__state="PUBLISHED",
                        state="DRAFT",
                        section="NORMAL",
                    ).first()
                    if not round_:
                        raise ValidationError(
                            "Generate a private Swiss preview before publishing it."
                        )
                    publish_swiss_round(
                        actor=request.user,
                        round_id=round_.pk,
                        expected_revision=revision,
                    )
                else:
                    generate_swiss_round(
                        actor=request.user,
                        stage_id=stage.pk,
                        expected_revision=revision,
                        regenerate=intent["regenerate"]
                        if intent
                        else form.cleaned_data["regenerate"],
                        allow_rematches=action == "rematch",
                        internal_reason=form.cleaned_data.get("internal_reason", ""),
                    )
            except ValidationError as error:
                form.add_error(None, error)
                if action == "generate" and error.messages == [
                    "No complete Swiss round is possible without a confirmed rematch exception."
                ]:
                    rematch_token = signing.dumps(
                        {
                            "stage_id": stage.pk,
                            "revision": revision,
                            "actor_id": request.user.pk,
                            "regenerate": form.cleaned_data["regenerate"],
                        },
                        salt="competitions.swiss_rematch",
                    )
                    extra.update(
                        rematch_token=rematch_token,
                        rematch_url=reverse(
                            "admin:competitions_swiss_rematch",
                            args=[competition.pk, stage.pk],
                        )
                        + "?"
                        + urlencode({"token": rematch_token}),
                    )
            else:
                return HttpResponseRedirect(
                    workspace_url(competition.pk, "bracket", stage_id=stage.pk)
                )
        title = {
            "generate": "Generate next Swiss round",
            "publish": "Publish saved Swiss round",
            "rematch": "Allow required rematches",
        }[action]
        return _action_response(
            request,
            title=title,
            form=form,
            opts=self.model._meta,
            change_url=workspace_url(competition.pk, "bracket", stage_id=stage.pk),
            extra={
                **extra,
                "description": "Review the saved private pairings, then publish separately. Publication validates the recorded rematch authorization.",
                "submit_label": title,
            },
        )

    def draw_tie_preview_view(self, request, draw_id):
        require_organizer(request.user, "competitions.change_competition")
        draw = get_object_or_404(
            StageDraw.objects.select_related("stage__competition"), pk=draw_id
        )
        return self._tie_preview_view(request, draw)

    def draw_tie_confirm_view(self, request, draw_id):
        require_organizer(request.user, "competitions.change_competition")
        draw = get_object_or_404(
            StageDraw.objects.select_related("stage__competition"), pk=draw_id
        )
        return self._tie_confirm_view(request, draw)

    def group_tie_preview_view(self, request, group_id):
        require_organizer(request.user, "competitions.change_competition")
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        group = get_object_or_404(
            StageGroup.objects.select_related("draw__stage__competition"), pk=group_id
        )
        return self._tie_preview_view(request, group.draw, group)

    def _tie_preview_view(self, request, draw, group=None):
        require_organizer(request.user, "competitions.change_competition")
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        form = QualificationTieForm(
            request.POST if request.method == "POST" else None,
            group=group,
            draw=draw,
            initial={"expected_revision": draw.stage.competition.revision},
        )
        extra = {
            "workspace_url": workspace_url(
                draw.stage.competition_id,
                "standings",
                stage_id=_stage_context_id(request, draw.stage),
            )
        }
        if request.method == "POST" and form.is_valid():
            try:
                data = form.cleaned_data
                preview = preview_qualification_tie(
                    actor=request.user,
                    draw_id=draw.pk,
                    group_id=group.pk if group else None,
                    **{
                        key: data[key]
                        for key in (
                            "expected_revision",
                            "tied_entry_ids",
                            "method",
                            "ordered_entry_ids",
                            "series_length",
                            "parent_resolution_id",
                        )
                    },
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                names = dict(draw.entries.values_list("pk", "entrant__display_name"))
                extra.update(
                    {
                        "token": preview["token"],
                        "form_action": reverse(
                            "admin:competitions_draw_tie_confirm", args=[draw.pk]
                        ),
                        "tie_preview": {
                            "group_name": group.name if group else draw.stage.name,
                            "method": preview["method"],
                            "places": preview["places"],
                            "ordered_entries": [
                                names[pk] for pk in preview["ordered_entry_ids"]
                            ],
                            "fixtures": [
                                [names[a], names[b]]
                                for r in preview["fixtures"]
                                for a, b in r["pairings"]
                            ],
                            "series_length": preview["series_length"],
                        },
                        "submit_label": "Confirm qualification tie",
                    }
                )
                return _action_response(
                    request,
                    title="Review qualification tie",
                    form=TieReasonForm(),
                    opts=self.model._meta,
                    change_url=extra["workspace_url"],
                    extra=extra,
                )
        return _action_response(
            request,
            title="Resolve qualification tie",
            form=form,
            opts=self.model._meta,
            change_url=extra["workspace_url"],
            extra={**extra, "submit_label": "Preview tie choice"},
        )

    def group_tie_confirm_view(self, request, group_id):
        require_organizer(request.user, "competitions.change_competition")
        group = get_object_or_404(
            StageGroup.objects.select_related("draw__stage__competition"), pk=group_id
        )
        return self._tie_confirm_view(request, group.draw, group)

    def _tie_confirm_view(self, request, draw, group=None):
        require_organizer(request.user, "competitions.change_competition")
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        form = TieReasonForm(request.POST)
        if form.is_valid():
            try:
                payload = signing.loads(
                    request.POST.get("token", ""), salt=TIE_SALT, max_age=3600
                )
                if payload.get("draw_id") != draw.pk or (
                    group and payload.get("group_id") != group.pk
                ):
                    raise ValidationError(
                        "This tie preview belongs to a different draw or group."
                    )
                confirm_qualification_tie(
                    actor=request.user,
                    token=request.POST.get("token", ""),
                    internal_reason=form.cleaned_data["internal_reason"],
                )
            except (ValidationError, signing.BadSignature) as error:
                form.add_error(None, str(error))
            else:
                return HttpResponseRedirect(
                    workspace_url(
                        draw.stage.competition_id,
                        "standings",
                        stage_id=_stage_context_id(request, draw.stage),
                    )
                )
        return _action_response(
            request,
            title="Confirm qualification tie",
            form=form,
            opts=self.model._meta,
            change_url=workspace_url(
                draw.stage.competition_id,
                "standings",
                stage_id=_stage_context_id(request, draw.stage),
            ),
            extra={"token": request.POST.get("token", "")},
        )
