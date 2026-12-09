"""Private, exclusively created files for disposable browser fixtures."""

import json
import os
from pathlib import Path


def write_private_fixture(path: Path, payload: dict) -> None:
    # O_EXCL atomically rejects existing paths (including symlinks); permissions
    # apply at creation, before any capability bytes are written.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(payload, stream)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def seed_swiss_browser_fixtures(*, organizer):
    """Real guarded commands in the harness's disposable database only."""
    from datetime import timedelta
    from decimal import Decimal

    from django.utils import timezone

    from registrations.dev_seed import SeedCatalog, _seed_swiss
    from registrations.models import Registration, RegistrationMember
    from tournaments.models import Game, Tournament, TournamentGame

    now = timezone.now()
    tournament = Tournament.objects.create(
        name="Swiss Journey Test",
        slug="swiss-journey-test",
        students_only=False,
        is_published=True,
    )
    divisions = {}
    for slug, count in (("chess", 9), ("valorant", 16), ("workflow", 9), ("repeat", 4)):
        division = TournamentGame.objects.create(
            tournament=tournament,
            game=Game.objects.create(name=f"swiss-{slug}", slug=f"swiss-{slug}"),
            main_roster_size=1 if slug == "chess" else 2,
            substitute_limit=0,
            registration_opens_at=now - timedelta(days=2),
            registration_closes_at=now - timedelta(days=1),
            fee_amount=Decimal("0.00"),
            fee_currency="VND",
        )
        divisions[f"swiss-{slug}"] = division
        if slug in ("workflow", "repeat"):
            for index in range(1, count + 1):
                registration = Registration.objects.create(
                    tournament_game=division,
                    team_name=f"Swiss Team {index}",
                    status="APPROVED",
                    fee_amount_snapshot="0.00",
                    fee_currency_snapshot="VND",
                    contact_email_snapshot=f"private-swiss-{index}@example.invalid",
                )
                for member in range(1, 3):
                    RegistrationMember.objects.create(
                        registration=registration,
                        gamer_tag_snapshot=f"SW-{index}-{member}",
                        is_captain=member == 1,
                        display_order=member,
                    )
    _seed_swiss(
        now=now,
        organizer=organizer,
        catalog=SeedCatalog({tournament.slug: tournament}, divisions),
    )


def seed_lifecycle_browser_fixtures(*, organizer):
    from django.utils import timezone

    from registrations.dev_seed import _seed_lifecycle

    return _seed_lifecycle(now=timezone.now(), organizer=organizer)


def seed_lifecycle_swiss_fixture(*, organizer):
    from datetime import timedelta

    from django.utils import timezone

    from competitions.commands import (
        configure_elimination,
        create_competition,
        publish_draw,
        select_entrants,
    )
    from competitions.swiss_commands import configure_swiss, save_swiss_draw
    from registrations.dev_seed import _upsert_development_team
    from tournaments.models import Game, Tournament, TournamentGame

    now = timezone.now()
    tournament = Tournament.objects.get(slug="dev-usec-lifecycle")
    division = TournamentGame.objects.create(
        tournament=tournament,
        game=Game.objects.create(name="Lifecycle Swiss", slug="lifecycle-swiss"),
        main_roster_size=2,
        substitute_limit=0,
        registration_opens_at=now - timedelta(days=2),
        registration_closes_at=now - timedelta(days=1),
        fee_amount=0,
        fee_currency="VND",
    )
    registrations = [
        _upsert_development_team(
            now=now, organizer=organizer, division=division, team_prefix="LS", index=i
        )
        for i in range(1, 7)
    ]
    competition = create_competition(actor=organizer, tournament_game_id=division.pk)
    configure_swiss(
        actor=organizer,
        competition_id=competition.pk,
        expected_revision=competition.revision,
        name="Swiss",
        format="SWISS_FIXED",
        series_mode="BEST_OF",
        default_series_length=1,
        round_count=3,
        win_target=None,
        loss_limit=None,
        advancement_count=2,
        win_points=3,
        draw_points=1,
        loss_points=0,
        tiebreaks=["OPPONENT_POINTS", "GAME_DIFFERENCE", "GAMES_WON"],
    )
    competition.refresh_from_db()
    configure_elimination(
        actor=organizer,
        competition_id=competition.pk,
        expected_revision=competition.revision,
        stage_sequence=2,
        name="Playoffs",
        format="SINGLE_ELIMINATION",
        default_series_length=1,
    )
    competition.refresh_from_db()
    entrants = select_entrants(
        actor=organizer,
        competition_id=competition.pk,
        expected_revision=competition.revision,
        registration_ids=[r.pk for r in registrations],
    )
    competition.refresh_from_db()
    save_swiss_draw(
        actor=organizer,
        competition_id=competition.pk,
        expected_revision=competition.revision,
        ordered_entrant_ids=[e.pk for e in entrants],
    )
    competition.refresh_from_db()
    publish_draw(
        actor=organizer,
        competition_id=competition.pk,
        expected_revision=competition.revision,
    )


# Only ever stored in the harness's throwaway database, which listens on 127.0.0.1.
REALTIME_GUEST_CREDENTIAL = "ab" * 32


def seed_realtime_browser_fixtures(*, organizer, player):
    """A published one-match bracket plus two registrations waiting for review."""
    import hashlib
    from datetime import timedelta

    from django.utils import timezone

    from competitions.commands import (
        configure_elimination,
        create_competition,
        publish_draw,
        save_elimination_draw,
        select_entrants,
    )
    from registrations.models import (
        Registration,
        RegistrationAccess,
        RegistrationMember,
        RegistrationStatusEvent,
    )
    from tournaments.models import Game, Tournament, TournamentGame

    tournament = Tournament.objects.create(
        name="Realtime Journey Test", slug="realtime-journey-test", is_published=True
    )
    divisions = {}
    for slug in ("live-bracket", "live-submitter", "live-guest"):
        divisions[slug] = TournamentGame.objects.create(
            tournament=tournament,
            game=Game.objects.create(name=slug, slug=f"realtime-{slug}"),
            main_roster_size=1,
            substitute_limit=0,
            registration_opens_at=timezone.now() - timedelta(days=1),
            registration_closes_at=timezone.now() + timedelta(days=1),
            registration_capacity=100,
            fee_amount="0.00",
            fee_currency="VND",
        )

    def registration(division, tag, status, **extra):
        item = Registration.objects.create(
            tournament_game=division,
            status=status,
            fee_amount_snapshot="0.00",
            fee_currency_snapshot="VND",
            **extra,
        )
        RegistrationMember.objects.create(
            registration=item,
            gamer_tag_snapshot=tag,
            is_captain=True,
            display_order=1,
        )
        RegistrationStatusEvent.objects.create(
            registration=item, from_status="", to_status=status
        )
        return item

    entrants = [
        registration(divisions["live-bracket"], f"Live Player {n}", "APPROVED")
        for n in (1, 2)
    ]
    competition = create_competition(
        actor=organizer, tournament_game_id=divisions["live-bracket"].pk
    )
    configure_elimination(
        format="SINGLE_ELIMINATION",
        actor=organizer,
        competition_id=competition.pk,
        expected_revision=competition.revision,
        name="Live bracket",
        default_series_length=3,
    )
    competition.refresh_from_db()
    selected = select_entrants(
        actor=organizer,
        competition_id=competition.pk,
        expected_revision=competition.revision,
        registration_ids=[item.pk for item in entrants],
    )
    competition.refresh_from_db()
    save_elimination_draw(
        actor=organizer,
        competition_id=competition.pk,
        expected_revision=competition.revision,
        entrant_order=[item.pk for item in selected],
    )
    competition.refresh_from_db()
    publish_draw(
        actor=organizer,
        competition_id=competition.pk,
        expected_revision=competition.revision,
    )

    registration(
        divisions["live-submitter"], "Live Submitter", "SUBMITTED", submitted_by=player
    )
    guest = registration(divisions["live-guest"], "Live Guest", "SUBMITTED")
    RegistrationAccess.objects.create(
        registration=guest,
        credential_hash=hashlib.sha256(
            REALTIME_GUEST_CREDENTIAL.encode("ascii")
        ).hexdigest(),
        request_digest="0" * 64,
    )
