import json
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.tests.factories import create_account
from config.dashboard import _attention
from registrations.admin import PaymentSettingsAdmin, RegistrationAdmin
from registrations.models import PaymentIntent, PaymentSettings, Registration
from registrations.payment_attempts import submit_payment_attempt
from registrations.payments import create_payment_intent, reserve_payment_reference
from registrations.reservations import expire_due_registrations
from registrations.services import approve_registration, start_review
from tournaments.models import Game, Tournament, TournamentGame
from tournaments.payment_links import CLUB_FACEBOOK_URL, validate_club_facebook_url

from .images import payment_image


class FacebookPaymentLinkValidationTests(SimpleTestCase):
    def test_accepts_club_facebook_page_and_post_links(self):
        valid_urls = (
            "",
            "https://facebook.com/hcmusec",
            "https://www.facebook.com/hcmusec/",
            "https://www.facebook.com/hcmusec/posts/pfbid02abc123",
            "https://m.facebook.com/hcmusec/posts/123456789",
            "https://web.facebook.com/HCMUSEC/photos/987654321?locale=vi_VN",
        )
        for url in valid_urls:
            with self.subTest(url=url):
                validate_club_facebook_url(url)

    def test_rejects_non_club_or_unsafe_links(self):
        invalid_urls = (
            "http://facebook.com/hcmusec",
            "https://evil.example/hcmusec",
            "https://facebook.com.evil.example/hcmusec",
            "https://l.facebook.com/l.php?u=https://evil.example",
            "https://www.facebook.com/",
            "https://www.facebook.com/otherclub/posts/123",
            "https://www.facebook.com/hcmusec_fake/posts/123",
            "https://www.facebook.com/share/p/abc123/",
            "https://www.facebook.com/hcmusec/../otherclub",
            "https://www.facebook.com/hcmusec/%2e%2e/otherclub",
            "https://www.facebook.com/hcmusec%5cotherclub",
            "https://user@www.facebook.com/hcmusec",
            "https://www.facebook.com:8443/hcmusec",
            " https://www.facebook.com/hcmusec ",
        )
        for url in invalid_urls:
            with self.subTest(url=url), self.assertRaises(ValidationError):
                validate_club_facebook_url(url)


@override_settings(DEBUG=True, TURNSTILE_SECRET_KEY="")
class DisabledInAppPaymentsFlowTests(APITestCase):
    secret = "cd" * 32

    def setUp(self):
        self.owner = create_account(
            email="player-offapp@example.com",
            password="strong-password",
            first_name="OffApp",
            last_name="Player",
        )
        self.game = Game.objects.create(name="Valorant", slug="valorant")
        self.free_game = Game.objects.create(name="Chess", slug="chess")
        self.tournament = Tournament.objects.create(
            name="Spring Open",
            slug="spring-open",
            is_published=True,
        )
        now = timezone.now()
        self.paid_division = TournamentGame.objects.create(
            tournament=self.tournament,
            game=self.game,
            main_roster_size=1,
            substitute_limit=0,
            registration_opens_at=now - timedelta(hours=1),
            registration_closes_at=now + timedelta(days=2),
            fee_amount=Decimal("50000.00"),
            fee_currency="VND",
        )
        self.free_division = TournamentGame.objects.create(
            tournament=self.tournament,
            game=self.free_game,
            main_roster_size=1,
            substitute_limit=0,
            registration_opens_at=now - timedelta(hours=1),
            registration_closes_at=now + timedelta(days=2),
            fee_amount=Decimal("0.00"),
            fee_currency="VND",
        )

    def payload(self, division=None, **extra):
        division = self.paid_division if division is None else division
        return {
            "tournament_game": division.pk,
            "team_name": "",
            "submitter_role": "captain",
            "contact_facebook_snapshot": "https://facebook.com/player",
            "contact_phone_snapshot": "0901234567",
            "members": [
                {
                    "gamer_tag_snapshot": "OffApp#001",
                    "first_name_snapshot": "Player",
                    "last_name_snapshot": "One",
                    "date_of_birth_snapshot": "2005-01-01",
                    "student_id_snapshot": "23120001",
                    "institution_label": "HCMUS",
                    "is_captain": True,
                    "display_order": 1,
                }
            ],
            **extra,
        }

    def test_in_app_payments_are_disabled_by_default(self):
        self.assertFalse(settings.IN_APP_PAYMENTS_ENABLED)

    def test_public_paid_division_is_open_without_payment_settings_or_hold(self):
        self.assertEqual(PaymentSettings.objects.count(), 0)
        response = self.client.get(f"/api/tournaments/{self.tournament.slug}/")
        self.assertEqual(response.status_code, 200)
        paid = next(
            item
            for item in response.data["tournament_games"]
            if item["id"] == self.paid_division.pk
        )
        self.assertTrue(paid["payment_available"])
        self.assertIsNone(paid["payment_hold_minutes"])

    def test_paid_submission_skips_holds_and_resolves_facebook_link_hierarchy(self):
        response = self.client.post(
            "/api/registrations/submit/",
            self.payload(),
            format="json",
            HTTP_X_REGISTRATION_ACCESS=self.secret,
        )
        self.assertEqual(response.status_code, 201, response.data)
        registration = Registration.objects.get(pk=response.data["id"])
        self.assertIsNone(registration.payment_due_at)
        self.assertIsNone(registration.payment_hold_minutes_snapshot)
        self.assertFalse(
            PaymentIntent.objects.filter(registration=registration).exists()
        )
        self.assertEqual(response.data["payment_url"], CLUB_FACEBOOK_URL)
        self.assertEqual(expire_due_registrations(), 0)

        club_link = "https://www.facebook.com/hcmusec/posts/club-payment-post"
        PaymentSettings.objects.create(pk=1, payment_url=club_link)
        session = self.client.post(
            f"/api/registrations/{registration.pk}/payment-session/",
            {},
            format="json",
            HTTP_X_REGISTRATION_ACCESS=self.secret,
        )
        self.assertEqual(session.status_code, 200)
        self.assertFalse(session.data["can_upload_proof"])
        self.assertIsNone(session.data["instructions"])
        self.assertEqual(session.data["registration"]["payment_url"], club_link)

        tournament_link = "https://www.facebook.com/hcmusec/posts/spring-open-post"
        self.tournament.payment_url = tournament_link
        self.tournament.full_clean()
        self.tournament.save(update_fields=["payment_url"])
        resumed = self.client.post(
            "/api/registrations/resume/",
            {},
            format="json",
            HTTP_X_REGISTRATION_ACCESS=self.secret,
        )
        self.assertEqual(resumed.status_code, 200)
        self.assertEqual(resumed.data["registration"]["payment_url"], tournament_link)

        free_response = self.client.post(
            "/api/registrations/submit/",
            self.payload(division=self.free_division),
            format="json",
        )
        self.assertEqual(free_response.status_code, 201, free_response.data)
        self.assertIsNone(free_response.data["payment_url"])

    def test_payment_session_hides_historical_bank_details_when_disabled(self):
        registration = Registration.objects.create(
            tournament_game=self.paid_division,
            submitted_by=self.owner,
            status=Registration.Status.SUBMITTED,
            fee_amount_snapshot=Decimal("50000.00"),
            fee_currency_snapshot="VND",
        )
        PaymentIntent.objects.create(
            registration=registration,
            tournament_game=self.paid_division,
            reference="USECHISTORICAL",
            amount=Decimal("50000.00"),
            currency="VND",
            bank_name_snapshot="Historical Bank",
            bank_bin_snapshot="970436",
            account_number_snapshot="0012345678",
            account_holder_snapshot="HCMUSEC",
        )
        self.client.force_authenticate(self.owner)
        session = self.client.post(
            f"/api/registrations/{registration.pk}/payment-session/",
            {},
            format="json",
        )
        self.assertEqual(session.status_code, 200)
        self.assertIsNone(session.data["instructions"])
        self.assertFalse(session.data["can_upload_proof"])

    def test_submit_rejects_proof_file_and_payment_endpoints_are_disabled(self):
        multipart = self.client.post(
            "/api/registrations/submit/",
            {
                "payload": json.dumps(self.payload()),
                "proof_file": payment_image(),
            },
            format="multipart",
        )
        self.assertEqual(multipart.status_code, 400)
        self.assertIn("proof_file", multipart.data)

        created = self.client.post(
            "/api/registrations/submit/",
            self.payload(),
            format="json",
            HTTP_X_REGISTRATION_ACCESS=self.secret,
        )
        self.assertEqual(created.status_code, 201)
        pk = created.data["id"]

        self.client.force_authenticate(self.owner)
        owner_reg = Registration.objects.create(
            tournament_game=self.paid_division,
            submitted_by=self.owner,
            status=Registration.Status.SUBMITTED,
            fee_amount_snapshot=Decimal("50000.00"),
            fee_currency_snapshot="VND",
        )

        for url, data, fmt in (
            (
                f"/api/registrations/{pk}/payment-proof/",
                {"proof_file": payment_image()},
                "multipart",
            ),
            (
                f"/api/registrations/{owner_reg.pk}/payment-attempts/",
                {
                    "amount": "50000.00",
                    "currency": "VND",
                    "proof_file": payment_image(),
                },
                "multipart",
            ),
            (f"/api/registrations/{owner_reg.pk}/payment-reference/", {}, "json"),
            (f"/api/registrations/{owner_reg.pk}/payment-instructions/", {}, "json"),
            (
                "/api/payment-references/",
                {"tournament_game": self.paid_division.pk},
                "json",
            ),
        ):
            with self.subTest(url=url):
                response = self.client.post(
                    url,
                    data,
                    format=fmt,
                    HTTP_X_REGISTRATION_ACCESS=self.secret,
                )
                self.assertEqual(response.status_code, 404)

        with self.assertRaises(ValidationError):
            submit_payment_attempt(
                actor=self.owner,
                registration_id=owner_reg.pk,
                amount=Decimal("50000.00"),
                currency="VND",
                proof_file=payment_image(),
            )
        with self.assertRaises(ValidationError):
            create_payment_intent(tournament_game=self.paid_division)
        with self.assertRaises(ValidationError):
            reserve_payment_reference(tournament_game_id=self.paid_division.pk)


class DisabledInAppPaymentsAdminApprovalTests(TestCase):
    def setUp(self):
        self.organizer = create_account(
            email="organizer-offapp@example.com",
            password="strong-password",
            first_name="OffApp",
            last_name="Organizer",
            is_staff=True,
        )
        group, _ = Group.objects.get_or_create(name="Organizers")
        group.permissions.add(
            *Permission.objects.filter(
                codename__in=(
                    "view_registration",
                    "change_registration",
                    "view_paymentsettings",
                )
            )
        )
        self.organizer.groups.add(group)
        game = Game.objects.create(name="TFT", slug="tft")
        tournament = Tournament.objects.create(
            name="Autumn TFT", slug="autumn-tft", is_published=True
        )
        division = TournamentGame.objects.create(
            tournament=tournament,
            game=game,
            main_roster_size=1,
            substitute_limit=0,
            registration_opens_at=timezone.now() - timedelta(hours=1),
            registration_closes_at=timezone.now() + timedelta(days=1),
            fee_amount=Decimal("50000.00"),
            fee_currency="VND",
        )
        self.registration = Registration.objects.create(
            tournament_game=division,
            status=Registration.Status.SUBMITTED,
            fee_amount_snapshot=Decimal("50000.00"),
            fee_currency_snapshot="VND",
        )

    def test_organizer_can_approve_paid_entry_without_proof_and_admin_reflects_external_mode(
        self,
    ):
        start_review(actor=self.organizer, registration_id=self.registration.pk)
        request = RequestFactory().get("/admin/")
        request.user = self.organizer

        attention = {item["label"]: item["count"] for item in _attention(request)}
        self.assertEqual(attention, {"Under review, ready to decide": 1})

        reg_admin = RegistrationAdmin(Registration, AdminSite())
        self.registration.refresh_from_db()
        self.assertTrue(reg_admin._can_approve(request, self.registration))
        self.assertEqual(
            reg_admin._approval_label(self.registration), "Approve registration"
        )

        self.client.force_login(self.organizer)
        detail = self.client.get(
            reverse(
                "admin:registrations_registration_change", args=[self.registration.pk]
            )
        )
        self.assertContains(
            detail,
            f"Confirmed outside the app (transfer note #{self.registration.pk})",
        )

        approved = approve_registration(
            actor=self.organizer,
            registration_id=self.registration.pk,
            note="Confirmed transfer on club statement.",
        )
        self.assertEqual(approved.status, Registration.Status.APPROVED)

        payment_settings_admin = PaymentSettingsAdmin(PaymentSettings, AdminSite())
        self.assertEqual(
            payment_settings_admin.get_fields(request),
            ("payment_url",),
        )
