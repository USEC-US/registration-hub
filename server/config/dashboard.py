"""Admin home page: what needs attention, current events, and how to build one."""

from django.conf import settings
from django.contrib import admin
from django.db.models import Exists, F, OuterRef, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode

from competitions.models import Competition
from registrations.models import PaymentAttempt, Registration
from tournaments.models import Game, Tournament
from tournaments.overview import division_overview

from .admin_navigation import can_view


def _registrations_url(status: str) -> str:
    query = urlencode({"status__exact": status})
    return f"{reverse('admin:registrations_registration_changelist')}?{query}"


def _attention(request) -> list[dict]:
    if not can_view(Registration)(request):
        return []
    under_review = Registration.objects.filter(status=Registration.Status.UNDER_REVIEW)
    # Database form of RegistrationAdmin._approval_needs_payment.
    waiting_on_payment = (
        Q(fee_amount_snapshot__gt=0)
        & ~Exists(
            PaymentAttempt.objects.filter(
                registration=OuterRef("pk"), status=PaymentAttempt.Status.VERIFIED
            )
        )
        if settings.IN_APP_PAYMENTS_ENABLED
        else Q(pk__in=())
    )
    items = [
        (
            "New registrations to review",
            Registration.objects.filter(status=Registration.Status.SUBMITTED).count(),
            _registrations_url(Registration.Status.SUBMITTED),
        ),
        (
            "Under review, waiting on payment",
            under_review.filter(waiting_on_payment).count(),
            _registrations_url(Registration.Status.UNDER_REVIEW),
        ),
        (
            "Under review, ready to decide",
            under_review.exclude(waiting_on_payment).count(),
            _registrations_url(Registration.Status.UNDER_REVIEW),
        ),
    ]
    return [
        {"label": label, "count": count, "url": url}
        for label, count, url in items
        if count
    ]


def _events(request, now) -> list[tuple]:
    if not can_view(Tournament)(request):
        return []
    tournaments = list(
        Tournament.objects.filter(
            Q(ends_at__isnull=True) | Q(ends_at__gte=now)
        ).order_by(F("starts_at").asc(nulls_last=True), "name")
    )
    rows = division_overview(tournaments, request.user, now)
    return [(tournament, rows[tournament.pk]) for tournament in tournaments]


def _can_add(model):
    return lambda request: admin.site.get_model_admin(model).has_add_permission(request)


def _build_steps(request) -> list[dict]:
    steps = (
        (
            "Add the game",
            can_view(Game),
            reverse("admin:tournaments_game_changelist"),
        ),
        (
            "Create the tournament and its divisions",
            _can_add(Tournament),
            reverse("admin:tournaments_tournament_add"),
        ),
        (
            "Review registrations",
            can_view(Registration),
            reverse("admin:registrations_registration_changelist"),
        ),
        (
            "Create the bracket",
            can_view(Competition),
            reverse("admin:competitions_competition_changelist"),
        ),
    )
    return [
        {"label": label, "url": url if allowed(request) else None}
        for label, allowed, url in steps
    ]


def dashboard_callback(request, context: dict) -> dict:
    now = timezone.now()
    context.update(
        attention=_attention(request),
        events=_events(request, now),
        build_steps=_build_steps(request),
    )
    return context
