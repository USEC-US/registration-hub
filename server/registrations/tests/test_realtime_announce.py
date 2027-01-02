from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group, Permission
from django.utils import timezone

from accounts.tests.factories import create_account
from realtime.tests.notifications import captured_notifications
from registrations.models import PaymentAttempt, Registration
from registrations.reservations import expire_due_registrations
from registrations.services import (
    RegistrationMemberInput,
    approve_registration,
    reject_registration,
    start_review,
    submit_payment_attempt,
    submit_registration,
)
from tournaments.models import Game, Tournament, TournamentGame

from .images import payment_image
from .payment_settings import configure_test_payments

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def payments(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    settings.IN_APP_PAYMENTS_ENABLED = True
    configure_test_payments()


@pytest.fixture
def captain():
    return create_account(email="captain@example.com")


@pytest.fixture
def organizer():
    user = create_account(email="organizer@example.com", is_staff=True)
    user.groups.add(Group.objects.get_or_create(name="Organizers")[0])
    user.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label="registrations",
            codename__in=("change_registration", "change_paymentattempt"),
        )
    )
    return user


@pytest.fixture
def division():
    return TournamentGame.objects.create(
        tournament=Tournament.objects.create(
            name="Summer", slug="summer", is_published=True
        ),
        game=Game.objects.create(name="Chess", slug="chess"),
        main_roster_size=1,
        substitute_limit=0,
        registration_opens_at=timezone.now() - timedelta(minutes=1),
        registration_closes_at=timezone.now() + timedelta(days=1),
        fee_amount="50000.00",
        fee_currency="VND",
    )


def submit(captain, division):
    return submit_registration(
        submitter_role="captain",
        contact_facebook_snapshot="https://facebook.com/example",
        contact_phone_snapshot="0900000000",
        submitted_by=captain,
        tournament_game_id=division.pk,
        team_name="",
        members=[
            RegistrationMemberInput(
                first_name_snapshot="Player",
                last_name_snapshot="Example",
                date_of_birth_snapshot=date(2005, 1, 1),
                student_id_snapshot="0012345",
                gamer_tag_snapshot="captain",
                school_snapshot="HCMUS",
                is_captain=True,
                display_order=1,
            )
        ],
    )


def topic(registration):
    return {"topic": f"registration:{registration.pk}"}


def test_submit_registration_announces(captain, division):
    captured = captured_notifications(lambda: submit(captain, division))
    registration = Registration.objects.get()
    assert captured == [topic(registration)]


def test_start_review_and_reject_announce(captain, organizer, division):
    registration = submit(captain, division)
    assert captured_notifications(
        lambda: start_review(actor=organizer, registration_id=registration.pk)
    ) == [topic(registration)]
    assert captured_notifications(
        lambda: reject_registration(
            actor=organizer, registration_id=registration.pk, note="No"
        )
    ) == [topic(registration)]


def test_approval_with_proof_delivers_one_message(captain, organizer, division):
    registration = submit(captain, division)
    start_review(actor=organizer, registration_id=registration.pk)
    PaymentAttempt.objects.create(
        registration=registration,
        method=PaymentAttempt.Method.MANUAL_PROOF,
        amount=registration.fee_amount_snapshot,
        currency=registration.fee_currency_snapshot,
        proof_file=payment_image(),
    )

    captured = captured_notifications(
        lambda: approve_registration(actor=organizer, registration_id=registration.pk)
    )

    assert captured == [topic(registration)]


def test_payment_proof_upload_announces(captain, division):
    registration = submit(captain, division)
    captured = captured_notifications(
        lambda: submit_payment_attempt(
            actor=captain,
            registration_id=registration.pk,
            amount=Decimal("50000.00"),
            currency="VND",
            proof_file=payment_image(),
        )
    )
    assert captured == [topic(registration)]


def test_expiry_announces(captain, division):
    registration = submit(captain, division)
    Registration.objects.filter(pk=registration.pk).update(
        payment_due_at=timezone.now() - timedelta(minutes=1)
    )
    captured = captured_notifications(
        lambda: expire_due_registrations(division_id=division.pk)
    )
    assert captured == [topic(registration)]
