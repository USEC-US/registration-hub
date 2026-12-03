"""Each division's state and next step, shared by the tournament page and home page."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.http import urlencode

from competitions.status import bracket_state
from config.admin_navigation import REGISTRATIONS_TO_REVIEW_QUERY
from config.organizers import is_organizer_staff
from registrations.models import Registration

from .models import Tournament, TournamentGame

_TO_REVIEW = REGISTRATIONS_TO_REVIEW_QUERY["status__in"].split(",")


@dataclass(frozen=True)
class NextStep:
    label: str
    url: str


@dataclass(frozen=True)
class DivisionRow:
    division: TournamentGame
    window: str
    to_review: int
    approved: int
    capacity: int | None
    bracket: str
    next_step: NextStep | None
    note: str
    edit_url: str


def _when(value: datetime) -> str:
    return date_format(timezone.localtime(value), "SHORT_DATETIME_FORMAT")


_PERMISSIONS = (
    "registrations.view_registration",
    "competitions.add_competition",
    "competitions.view_competition",
    "tournaments.change_tournamentgame",
)


def _allowed(user) -> set[str]:
    # Checked once per call: is_organizer_staff queries the user's groups.
    if not is_organizer_staff(user):
        return set()
    return {permission for permission in _PERMISSIONS if user.has_perm(permission)}


def _competition(division: TournamentGame):
    try:
        return division.competition
    except ObjectDoesNotExist:
        return None


def _next_step(division, competition, to_review, allowed, now) -> NextStep | None:
    # First matching rule wins; a missing permission hides it rather than falling through.
    if competition is None and to_review:
        if "registrations.view_registration" not in allowed:
            return None
        query = {
            "tournament_game__id__exact": division.pk,
            **REGISTRATIONS_TO_REVIEW_QUERY,
        }
        return NextStep(
            f"Review registrations ({to_review})",
            f"{reverse('admin:registrations_registration_changelist')}?{urlencode(query)}",
        )
    if competition is None and division.registration_opens_at <= now:
        if "competitions.add_competition" not in allowed:
            return None
        return NextStep(
            "Create bracket",
            reverse(
                "admin:competitions_competition_create_for_division", args=[division.pk]
            ),
        )
    if competition is not None:
        if "competitions.view_competition" not in allowed:
            return None
        return NextStep(
            "Open bracket",
            reverse("admin:competitions_competition_change", args=[competition.pk]),
        )
    return None


def _window(division, now) -> str:
    if now < division.registration_opens_at:
        return f"Opens {_when(division.registration_opens_at)}"
    if now < division.registration_closes_at:
        return f"Open until {_when(division.registration_closes_at)}"
    return "Closed"


def division_overview(
    tournaments: Iterable[Tournament], user, now: datetime
) -> dict[int, list[DivisionRow]]:
    """Rows keyed by tournament id, divisions ordered by game name."""
    ids = [tournament.pk for tournament in tournaments]
    divisions = (
        TournamentGame.objects.filter(tournament_id__in=ids)
        .select_related("game", "competition")
        .prefetch_related("competition__stages")
        .annotate(
            _to_review=Count(
                "registrations", filter=Q(registrations__status__in=_TO_REVIEW)
            ),
            _approved=Count(
                "registrations",
                filter=Q(registrations__status=Registration.Status.APPROVED),
            ),
        )
        .order_by("game__name")
    )
    allowed = _allowed(user)
    rows: dict[int, list[DivisionRow]] = {pk: [] for pk in ids}
    for division in divisions:
        competition = _competition(division)
        next_step = _next_step(division, competition, division._to_review, allowed, now)
        not_open = now < division.registration_opens_at
        rows[division.tournament_id].append(
            DivisionRow(
                division=division,
                window=_window(division, now),
                to_review=division._to_review,
                approved=division._approved,
                capacity=division.registration_capacity,
                bracket=bracket_state(competition),
                next_step=next_step,
                note=(
                    f"Registration opens {_when(division.registration_opens_at)}"
                    if next_step is None and not_open
                    else ""
                ),
                edit_url=(
                    reverse(
                        "admin:tournaments_tournamentgame_change", args=[division.pk]
                    )
                    if "tournaments.change_tournamentgame" in allowed
                    else ""
                ),
            )
        )
    return rows
