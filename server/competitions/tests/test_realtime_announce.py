from datetime import timedelta

import pytest
from django.db import transaction
from django.utils import timezone

from accounts.tests.factories import create_account
from competitions.commands import (
    configure_elimination,
    create_competition,
    finalize_match,
    publish_draw,
    save_elimination_draw,
    select_entrants,
)
from competitions.models import Match
from realtime.tests.notifications import captured_notifications
from registrations.models import Registration, RegistrationMember
from tournaments.models import Game, Tournament, TournamentGame

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def actor():
    return create_account(
        email="announce@example.com", is_staff=True, is_superuser=True
    )


def build_division(*, published=True):
    tournament = Tournament.objects.create(
        name="Cup", slug="cup", is_published=published
    )
    division = TournamentGame.objects.create(
        tournament=tournament,
        game=Game.objects.create(name="Chess", slug="chess"),
        main_roster_size=1,
        substitute_limit=0,
        registration_opens_at=timezone.now() - timedelta(days=1),
        registration_closes_at=timezone.now() + timedelta(days=1),
        fee_amount="0.00",
        fee_currency="VND",
    )
    for index in (1, 2):
        registration = Registration.objects.create(
            tournament_game=division,
            status=Registration.Status.APPROVED,
            fee_amount_snapshot="0.00",
            fee_currency_snapshot="VND",
        )
        RegistrationMember.objects.create(
            registration=registration,
            gamer_tag_snapshot=f"Player {index}",
            is_captain=True,
            display_order=1,
        )
    return division


def saved_draw(actor, division):
    """Everything up to, but not including, publish_draw."""
    competition = create_competition(actor=actor, tournament_game_id=division.pk)
    configure_elimination(
        format="SINGLE_ELIMINATION",
        actor=actor,
        competition_id=competition.pk,
        expected_revision=competition.revision,
        name="Final bracket",
        default_series_length=3,
    )
    competition.refresh_from_db()
    entrants = select_entrants(
        actor=actor,
        competition_id=competition.pk,
        expected_revision=competition.revision,
        registration_ids=list(division.registrations.values_list("pk", flat=True)),
    )
    competition.refresh_from_db()
    draw = save_elimination_draw(
        actor=actor,
        competition_id=competition.pk,
        expected_revision=competition.revision,
        entrant_order=[item.pk for item in entrants],
    )
    competition.refresh_from_db()
    return competition, draw


def publish(actor, competition):
    publish_draw(
        actor=actor,
        competition_id=competition.pk,
        expected_revision=competition.revision,
    )
    competition.refresh_from_db()


def finalize(actor, competition, draw):
    match = Match.objects.get(round__draw=draw)
    finalize_match(
        actor=actor,
        match_id=match.pk,
        expected_revision=competition.revision,
        outcome=Match.Outcome.PLAYED,
        side_one_score=2,
        side_two_score=0,
    )


def test_publishing_first_stage_announces(actor):
    division = build_division()
    competition, _ = saved_draw(actor, division)

    captured = captured_notifications(lambda: publish(actor, competition))

    competition.refresh_from_db()
    assert captured == [
        {"topic": f"division:{division.pk}", "revision": competition.revision}
    ]


def test_public_result_announces_once(actor):
    division = build_division()
    competition, draw = saved_draw(actor, division)
    publish(actor, competition)

    captured = captured_notifications(lambda: finalize(actor, competition, draw))

    competition.refresh_from_db()
    assert captured == [
        {"topic": f"division:{division.pk}", "revision": competition.revision}
    ]


def test_unpublished_tournament_never_announces(actor):
    division = build_division(published=False)
    competition, draw = saved_draw(actor, division)

    def act():
        publish(actor, competition)
        finalize(actor, competition, draw)

    assert captured_notifications(act) == []


def test_draft_competition_never_announces(actor):
    division = build_division()

    def act():
        saved_draw(actor, division)  # creates, configures and saves; never publishes

    assert captured_notifications(act) == []


def test_rolled_back_result_never_announces(actor):
    division = build_division()
    competition, draw = saved_draw(actor, division)
    publish(actor, competition)

    def act():
        with transaction.atomic():
            finalize(actor, competition, draw)
            transaction.set_rollback(True)

    assert captured_notifications(act) == []
