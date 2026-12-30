from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse

from config.organizers import require_organizer

from .admin_results import (
    active_seats,
    check_tft_row,
    ready_game_ids,
    record_tft_row,
    recorded_game_row,
    tft_blocks,
)
from .admin_shared import CompetitionAdminMixinBase, _action_response
from .admin_workspace import tft_correction_display, workspace_url
from .forms import CorrectionReasonForm, RevisionForm, TftGameForm, TftMoveForm
from .models import Competition, Lobby, LobbyGame, LobbyRotation, Stage, StageDraw
from .tft_commands import (
    apply_tft_correction,
    apply_tft_move,
    generate_tft_rotation,
    preview_tft_correction,
    preview_tft_move,
    publish_tft_rotation,
    record_tft_game,
    review_tft_correction,
)


class TftAdminMixin(CompetitionAdminMixinBase):
    def _tft_competition(self, request, competition_id):
        require_organizer(request.user, "competitions.change_competition")
        return get_object_or_404(Competition, pk=competition_id)

    def _tft_form_view(
        self,
        request,
        competition,
        back,
        *,
        title,
        description,
        form_class,
        command,
        form_kwargs=None,
        initial=None,
    ):
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        form = form_class(
            request.POST if request.method == "POST" else None,
            initial={**(initial or {}), "expected_revision": competition.revision},
            **(form_kwargs or {}),
        )
        if request.method == "POST" and form.is_valid():
            try:
                data = form.cleaned_data.copy()
                command(data.pop("expected_revision"), data)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                self.message_user(request, f"{title} completed.", messages.SUCCESS)
                return HttpResponseRedirect(back)
        return _action_response(
            request,
            title=title,
            form=form,
            opts=self.model._meta,
            change_url=back,
            extra={"description": description, "submit_label": title},
        )

    def tft_rotation_generate_view(self, request, competition_id, stage_id):
        competition, stage = self._plan_stage(request, competition_id, stage_id)
        if stage.format != Stage.Format.TFT:
            raise Http404
        return self._tft_form_view(
            request,
            competition,
            workspace_url(competition.pk, "bracket", stage_id=stage.pk),
            title="Generate next TFT rotation",
            description="Seed the next rotation from current standings as a private preview, then publish it separately. A saved unpublished preview is replaced.",
            form_class=RevisionForm,
            command=lambda revision, data: generate_tft_rotation(
                actor=request.user, stage_id=stage.pk, expected_revision=revision
            ),
        )

    def tft_rotation_publish_view(self, request, competition_id, stage_id):
        competition, stage = self._plan_stage(request, competition_id, stage_id)
        if stage.format != Stage.Format.TFT:
            raise Http404

        def publish(revision, data):
            rotation = LobbyRotation.objects.filter(
                draw__stage=stage,
                draw__state=StageDraw.State.PUBLISHED,
                state=LobbyRotation.State.DRAFT,
                number__gt=1,
            ).first()
            if rotation is None:
                raise ValidationError(
                    "Generate a private re-seed before publishing it."
                )
            publish_tft_rotation(
                actor=request.user, rotation_id=rotation.pk, expected_revision=revision
            )

        return self._tft_form_view(
            request,
            competition,
            workspace_url(competition.pk, "bracket", stage_id=stage.pk),
            title="Publish saved TFT rotation",
            description="Publishing makes the previewed lobbies current and opens their games for scoring.",
            form_class=RevisionForm,
            command=publish,
        )

    def _tft_game(self, request, competition_id, game_id):
        competition = self._tft_competition(request, competition_id)
        game = get_object_or_404(
            LobbyGame.objects.select_related("lobby__rotation__draw__stage"),
            pk=game_id,
            lobby__rotation__draw__stage__competition=competition,
        )
        stage = game.lobby.rotation.draw.stage
        back = workspace_url(competition.pk, "bracket", stage_id=stage.pk)
        return competition, game, stage, back

    def results_tft_save_view(self, request, competition_id, game_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        require_organizer(request.user, "competitions.change_competition")
        game = get_object_or_404(
            LobbyGame.objects.select_related("lobby__rotation__draw__stage"),
            pk=game_id,
            lobby__rotation__draw__stage__competition_id=competition_id,
        )
        draw = game.lobby.rotation.draw
        before = ready_game_ids(draw)
        try:
            seat_ids = frozenset(
                int(value) for value in request.POST.get("seats", "").split(",")
            )
            check_tft_row(game.pk, seat_ids)
        except ValueError:
            return self._results_tft_block(
                request,
                draw,
                game.pk,
                ["This lobby's players could not be read. Refresh and try again."],
            )
        except ValidationError as error:
            return self._results_tft_block(request, draw, game.pk, error.messages)
        form = TftGameForm(
            {
                **request.POST.dict(),
                "expected_revision": draw.stage.competition.revision,
            },
            seats=active_seats(game),
            points=draw.stage.tft_points,
        )
        if not form.is_valid():
            errors = [e for field in form.errors.values() for e in field]
            return self._results_tft_block(request, draw, game.pk, errors)
        try:
            record_tft_row(
                actor=request.user,
                game_id=game.pk,
                seat_ids=seat_ids,
                placements=form.cleaned_data["placements"],
            )
        except (PermissionDenied, ValidationError) as error:
            messages_ = (
                [str(error)] if isinstance(error, PermissionDenied) else error.messages
            )
            return self._results_tft_block(request, draw, game.pk, messages_)
        return self._results_saved(
            request,
            draw,
            game_id=game.pk,
            recorded=recorded_game_row(draw, game.pk, request.user),
            new_blocks=tft_blocks(
                draw, request.user, only=ready_game_ids(draw) - before
            ),
        )

    def _results_tft_block(self, request, draw, game_id, errors):
        """Re-render a lobby from the database, keeping typed placements."""
        blocks = tft_blocks(draw, request.user, only={game_id})
        if blocks:
            block = blocks[0]
            for seat in block["seats"]:
                seat["value"] = request.POST.get(f"seat_{seat['id']}", "")
            return TemplateResponse(
                request,
                "admin/competitions/results/tft_block.html",
                {"block": block, "errors": errors},
            )
        return self._results_saved(
            request,
            draw,
            game_id=game_id,
            recorded=recorded_game_row(draw, game_id, request.user),
            errors=errors,
            note=False,
        )

    def tft_game_record_view(self, request, competition_id, game_id):
        competition, game, stage, back = self._tft_game(
            request, competition_id, game_id
        )
        seats = list(
            game.lobby.seats.filter(vacated_at__isnull=True)
            .select_related("entry__entrant")
            .order_by("seed")
        )
        shift = 8 - len(seats)
        return self._tft_form_view(
            request,
            competition,
            back,
            title="Record TFT game",
            description=(
                f"Lobby {game.lobby.number} · Game {game.number} · {len(seats)} players. "
                f"Choose each player's in-game placement, 1 to {len(seats)}, once each."
                + (
                    f" Recorded placement is in-game placement + {shift}."
                    if shift
                    else ""
                )
            ),
            form_class=TftGameForm,
            form_kwargs={"seats": seats, "points": stage.tft_points},
            command=lambda revision, data: record_tft_game(
                actor=request.user,
                game_id=game.pk,
                expected_revision=revision,
                placements=data["placements"],
            ),
        )

    def tft_game_correct_view(self, request, competition_id, game_id):
        competition, game, stage, back = self._tft_game(
            request, competition_id, game_id
        )
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        if game.recorded_at is None:
            raise Http404
        context = {
            "description": f"Lobby {game.lobby.number} · Game {game.number}",
            "token": None,
        }
        if request.method == "POST" and request.POST.get("token"):
            token = request.POST["token"]
            form = CorrectionReasonForm(request.POST)
            if form.is_valid():
                try:
                    apply_tft_correction(
                        actor=request.user,
                        token=token,
                        internal_reason=form.cleaned_data["internal_reason"],
                        expected_game_id=game.pk,
                        expected_competition_id=competition.pk,
                    )
                except ValidationError as error:
                    form.add_error(None, error)
                else:
                    self.message_user(request, "Correction applied.", messages.SUCCESS)
                    return HttpResponseRedirect(back)
            try:
                impact = review_tft_correction(
                    actor=request.user,
                    token=token,
                    expected_game_id=game.pk,
                    expected_competition_id=competition.pk,
                )["impact"]
            except ValidationError as error:
                form.add_error(None, error)
            else:
                context.update(
                    token=token,
                    tft_impact=tft_correction_display(impact),
                    submit_label="Confirm correction",
                )
            return _action_response(
                request,
                title="Confirm TFT game correction",
                form=form,
                opts=self.model._meta,
                change_url=back,
                extra=context,
            )
        seats = [
            row.seat
            for row in game.placements.select_related("seat__entry__entrant").order_by(
                "seat__seed"
            )
        ]
        form = TftGameForm(
            request.POST if request.method == "POST" else None,
            seats=seats,
            points=stage.tft_points,
            initial={
                "expected_revision": competition.revision,
                **{
                    f"seat_{row.seat_id}": row.in_game_placement
                    for row in game.placements.all()
                },
            },
        )
        if request.method == "POST" and form.is_valid():
            try:
                preview = preview_tft_correction(
                    actor=request.user,
                    game_id=game.pk,
                    expected_revision=form.cleaned_data["expected_revision"],
                    placements=form.cleaned_data["placements"],
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                return _action_response(
                    request,
                    title="Confirm TFT game correction",
                    form=CorrectionReasonForm(),
                    opts=self.model._meta,
                    change_url=back,
                    extra={
                        **context,
                        "token": preview["token"],
                        "tft_impact": tft_correction_display(preview["impact"]),
                        "submit_label": "Confirm correction",
                    },
                )
        return _action_response(
            request,
            title="Correct TFT game",
            form=form,
            opts=self.model._meta,
            change_url=back,
            extra={**context, "submit_label": "Preview correction"},
        )

    def tft_move_view(self, request, competition_id, lobby_id):
        competition = self._tft_competition(request, competition_id)
        lobby = get_object_or_404(
            Lobby.objects.select_related("rotation__draw__stage"),
            pk=lobby_id,
            rotation__draw__stage__competition=competition,
        )
        stage = lobby.rotation.draw.stage
        back = workspace_url(competition.pk, "bracket", stage_id=stage.pk)
        try:
            move = preview_tft_move(
                actor=request.user,
                lobby_id=lobby.pk,
                expected_revision=competition.revision,
            )
        except ValidationError:
            move = None
        if move is None:
            self.message_user(
                request, "No move is available for this lobby.", messages.ERROR
            )
            return HttpResponseRedirect(back)
        mover = competition.entrants.get(pk=move["entrant_id"])
        return self._tft_form_view(
            request,
            competition,
            back,
            title="Move a player to a short lobby",
            description=(
                f"Move {mover.display_name} (seed {move['seed']}) from lobby "
                f"{move['from_lobby']} to lobby {move['to_lobby']} for the next game."
            ),
            form_class=TftMoveForm,
            command=lambda revision, data: apply_tft_move(
                actor=request.user,
                lobby_id=lobby.pk,
                expected_revision=revision,
                internal_reason=data["internal_reason"],
            ),
        )
