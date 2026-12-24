from django.db.models import Case, Count, Exists, F, OuterRef, Prefetch, Q, When
from django.utils import timezone
from rest_framework import viewsets
from rest_framework.permissions import AllowAny

from competitions.models import Stage
from registrations.reservations import active_registrations

from .models import Tournament, TournamentGame
from .serializers import _AVAILABILITY_TIME_CONTEXT_KEY, PublicTournamentSerializer


class PublicTournamentViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = PublicTournamentSerializer
    permission_classes = [AllowAny]
    lookup_field = "slug"

    def _availability_time(self):
        if not hasattr(self, "_availability_now"):
            self._availability_now = timezone.now()
        return self._availability_now

    def get_serializer_context(self):
        return {
            **super().get_serializer_context(),
            _AVAILABILITY_TIME_CONTEXT_KEY: self._availability_time(),
        }

    def get_queryset(self):
        tournament_games = TournamentGame.objects.select_related("game").annotate(
            active_registration_count=Count(
                "registrations",
                filter=Q(
                    registrations__in=active_registrations(
                        now=self._availability_time()
                    ).values("pk")
                ),
            ),
            bracket_published=Exists(
                Stage.objects.filter(
                    competition__tournament_game=OuterRef("pk"),
                    published_at__isnull=False,
                )
            ),
        )
        return (
            Tournament.objects.filter(is_published=True)
            .prefetch_related(Prefetch("tournament_games", queryset=tournament_games))
            .alias(
                finished_at=Case(
                    When(ends_at__lt=self._availability_time(), then="ends_at")
                )
            )
            # Finished ones go last, starting with the latest.
            .order_by(
                F("finished_at").desc(nulls_first=True),
                "-is_featured",
                "starts_at",
                "name",
                "pk",
            )
        )
