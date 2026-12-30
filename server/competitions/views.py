from contextlib import contextmanager
from threading import Lock

from django.core.cache import cache
from django.db import connection, transaction
from django.db.models import Prefetch, Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework.pagination import CursorPagination
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from config.db import release_connection

from .models import (
    ChangeSet,
    Competition,
    Lobby,
    LobbyGame,
    LobbyRotation,
    Match,
    MatchSlot,
    Round,
    Stage,
    StageDraw,
)
from .serializers import (
    PublicChangeSerializer,
    PublicCompetitionChangesResponseSerializer,
    PublicCompetitionSerializer,
    PublicMatchResponseSerializer,
    PublicRoundResponseSerializer,
    PublicStageResponseSerializer,
)


@contextmanager
def consistent_public_read():
    if connection.in_atomic_block:
        yield
        return
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute(
                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
                )
        yield


def _published_match_queryset():
    slots = MatchSlot.objects.select_related("resolved_entry__entrant").order_by(
        "position"
    )
    return Match.objects.select_related(
        "round__draw__stage__competition", "round__tie_resolution", "winner__entrant"
    ).prefetch_related(Prefetch("slots", queryset=slots))


def _published_round_queryset():
    return (
        Round.objects.filter(
            Q(state=Round.State.PUBLISHED)
            | (
                Q(state=Round.State.SUPERSEDED, draw__state=StageDraw.State.SUPERSEDED)
                | Q(state=Round.State.SUPERSEDED, section=Round.Section.TIEBREAK)
                & ~Q(
                    draw__stage__format__in=(
                        Stage.Format.SWISS_FIXED,
                        Stage.Format.SWISS_THRESHOLD,
                    )
                )
            ),
            published_at__isnull=False,
        )
        .select_related("draw__stage__competition", "group", "tie_resolution")
        .prefetch_related(
            "group__entries__entrant",
            "tie_resolution__contenders__entrant",
            Prefetch("matches", queryset=_published_match_queryset()),
        )
    )


def _published_rotation_queryset():
    """Published rotations of published draws, down to each game's placements."""
    lobbies = Lobby.objects.prefetch_related(
        "seats",
        Prefetch("games", queryset=LobbyGame.objects.prefetch_related("placements")),
    )
    return LobbyRotation.objects.filter(
        state=LobbyRotation.State.PUBLISHED, draw__state=StageDraw.State.PUBLISHED
    ).prefetch_related(Prefetch("lobbies", queryset=lobbies))


def _published_stage_queryset():
    draws = StageDraw.objects.filter(
        state__in=(StageDraw.State.PUBLISHED, StageDraw.State.SUPERSEDED),
        published_at__isnull=False,
    ).prefetch_related(
        "entries__entrant",
        "groups__entries__entrant",
        "groups__tie_resolutions__contenders",
        "tie_resolutions__contenders",
        Prefetch("rounds", queryset=_published_round_queryset()),
        Prefetch(
            "rotations",
            queryset=_published_rotation_queryset(),
            to_attr="published_rotations",
        ),
    )
    return (
        Stage.objects.filter(published_at__isnull=False)
        .select_related("competition", "champion")
        .prefetch_related(Prefetch("draws", queryset=draws))
    )


def _published_competitions():
    return Competition.objects.filter(
        tournament_game__tournament__is_published=True,
        stages__published_at__isnull=False,
    ).distinct()


def _published_competition_queryset():
    return (
        _published_competitions()
        .select_related(
            "tournament_game__tournament", "tournament_game__game", "ended_champion"
        )
        .prefetch_related(Prefetch("stages", queryset=_published_stage_queryset()))
    )


def _public_version(division_id: int) -> tuple:
    """Changes whenever the public bracket does; the names have no revision."""
    return get_object_or_404(
        _published_competitions().values_list(
            "revision",
            "tournament_game__tournament__name",
            "tournament_game__tournament__slug",
            "tournament_game__game__name",
        ),
        tournament_game_id=division_id,
    )


# Every open page refetches right after a result, so without this lock they would all
# build the same bracket at once.
_build_lock = Lock()


def _cached_public_competition(division_id: int):
    version, data = cache.get(f"public-competition:{division_id}", (None, None))
    return data if version == _public_version(division_id) else None


def _public_competition(division_id: int) -> dict:
    data = _cached_public_competition(division_id)
    if data is not None:
        return data
    release_connection()
    with _build_lock:
        data = _cached_public_competition(division_id)
        if data is None:
            with consistent_public_read():
                version = _public_version(division_id)
                competition = get_object_or_404(
                    _published_competition_queryset(), tournament_game_id=division_id
                )
                data = PublicCompetitionSerializer(competition).data
            # Data repaired by hand in the shell or database keeps its revision, so
            # do not trust the version forever.
            cache.set(f"public-competition:{division_id}", (version, data), timeout=60)
    return data


class PublicCompetitionView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(responses=PublicCompetitionSerializer)
    def get(self, request, division_id: int):
        return Response(_public_competition(division_id))


class PublicStageView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(responses=PublicStageResponseSerializer)
    def get(self, request, stage_id: int):
        with consistent_public_read():
            stage = get_object_or_404(
                _published_stage_queryset().filter(
                    competition__tournament_game__tournament__is_published=True
                ),
                pk=stage_id,
            )
            return Response(PublicStageResponseSerializer(stage).data)


class PublicRoundView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(responses=PublicRoundResponseSerializer)
    def get(self, request, round_id: int):
        with consistent_public_read():
            round_ = get_object_or_404(
                _published_round_queryset().filter(
                    draw__state__in=(
                        StageDraw.State.PUBLISHED,
                        StageDraw.State.SUPERSEDED,
                    ),
                    draw__published_at__isnull=False,
                    draw__stage__published_at__isnull=False,
                    draw__stage__competition__tournament_game__tournament__is_published=True,
                ),
                pk=round_id,
            )
            return Response(PublicRoundResponseSerializer(round_).data)


class PublicMatchView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(responses=PublicMatchResponseSerializer)
    def get(self, request, match_id: int):
        with consistent_public_read():
            match = get_object_or_404(
                _published_match_queryset().filter(
                    round__state__in=(Round.State.PUBLISHED, Round.State.SUPERSEDED),
                    round__published_at__isnull=False,
                    round__draw__state__in=(
                        StageDraw.State.PUBLISHED,
                        StageDraw.State.SUPERSEDED,
                    ),
                    round__draw__published_at__isnull=False,
                    round__draw__stage__published_at__isnull=False,
                    round__draw__stage__competition__tournament_game__tournament__is_published=True,
                ),
                pk=match_id,
            )
            return Response(PublicMatchResponseSerializer(match).data)


class PublicChangesPagination(CursorPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100
    ordering = "-revision"


class PublicCompetitionChangesView(APIView):
    permission_classes = [AllowAny]
    pagination_class = PublicChangesPagination

    @extend_schema(responses=PublicCompetitionChangesResponseSerializer)
    def get(self, request, division_id: int):
        with consistent_public_read():
            competition = get_object_or_404(
                _published_competitions(), tournament_game_id=division_id
            )
            queryset = ChangeSet.objects.filter(
                competition=competition,
                public_data__has_key="kind",
            ).order_by("-revision")
            if request.query_params.get("stage"):
                if not request.query_params["stage"].isdecimal():
                    raise Http404
                stage = get_object_or_404(
                    competition.stages.filter(published_at__isnull=False),
                    pk=request.query_params["stage"],
                )
                match_ids = list(
                    Match.objects.filter(
                        round__draw__stage=stage,
                        round__published_at__isnull=False,
                        round__draw__published_at__isnull=False,
                    ).values_list("pk", flat=True)
                )
                lifecycle_scope = Q(pk__in=[])
                for draw_id in stage.draws.filter(
                    published_at__isnull=False
                ).values_list("pk", flat=True):
                    lifecycle_scope |= Q(public_data__retired_draws__contains=[draw_id])
                entrant_ids = list(
                    stage.draws.filter(published_at__isnull=False).values_list(
                        "entries__entrant_id", flat=True
                    )
                )
                lifecycle_scope |= Q(public_data__entrant_id__in=entrant_ids)
                queryset = queryset.filter(
                    lifecycle_scope
                    | Q(public_data__stage_id=stage.pk)
                    | Q(public_data__match_id__in=match_ids)
                    | Q(
                        public_data__handoff_impact__retired_draws__contains=[
                            {"stage_id": stage.pk}
                        ]
                    )
                )
            paginator = self.pagination_class()
            page = paginator.paginate_queryset(queryset, request, view=self)
            response = paginator.get_paginated_response(
                PublicChangeSerializer(page, many=True).data
            )
            response.data["competition_revision"] = competition.revision
            return response
