import re
from datetime import date, timedelta

from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from unfold.enums import ActionVariant

from accounts.models import Institution
from accounts.tests.factories import create_account
from registrations.admin import RegistrationAdmin, RegistrationStatusEventInline
from registrations.models import (
    PaymentAttempt,
    PaymentIntent,
    Registration,
    RegistrationMember,
)
from registrations.tests.images import payment_image
from tournaments.models import Game, Tournament, TournamentGame


@override_settings(
    IN_APP_PAYMENTS_ENABLED=True,
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        },
    },
)
class RegistrationReviewPanelTests(TestCase):
    def setUp(self):
        self.actor = create_account(
            email="reviewer@example.com",
            password="strong-password",
            first_name="Review",
            last_name="Staff",
            is_staff=True,
        )
        self.group = Group.objects.create(name="Organizers")
        self.grant(
            "view_registration", "change_registration", "view_registrationmember"
        )
        self.actor.groups.add(self.group)
        division = TournamentGame.objects.create(
            tournament=Tournament.objects.create(name="Autumn", slug="autumn"),
            game=Game.objects.create(name="Valorant", slug="valorant"),
            main_roster_size=5,
            registration_opens_at=timezone.now() - timedelta(days=1),
            registration_closes_at=timezone.now() + timedelta(days=1),
            fee_amount="50000.00",
        )
        self.registration = Registration.objects.create(
            tournament_game=division,
            team_name="Team Alpha",
            team_tag="ALP",
            status=Registration.Status.UNDER_REVIEW,
            fee_amount_snapshot="50000.00",
            fee_currency_snapshot="VND",
        )
        self.change_url = reverse(
            "admin:registrations_registration_change", args=[self.registration.pk]
        )
        self.client.force_login(self.actor)

    def grant(self, *codenames):
        self.group.permissions.add(
            *Permission.objects.filter(
                content_type__app_label="registrations", codename__in=codenames
            )
        )

    def add_member(self, order, **fields):
        return RegistrationMember.objects.create(
            registration=self.registration,
            display_order=order,
            gamer_tag_snapshot=fields.pop("gamer_tag_snapshot", f"player#{order}"),
            **fields,
        )

    def add_payment(self):
        older = PaymentAttempt.objects.create(
            registration=self.registration,
            method=PaymentAttempt.Method.MANUAL_PROOF,
            status=PaymentAttempt.Status.REJECTED,
            amount="50000.00",
            currency="VND",
            proof_file=payment_image(),
        )
        newer = PaymentAttempt.objects.create(
            registration=self.registration,
            method=PaymentAttempt.Method.MANUAL_PROOF,
            amount="50000.00",
            currency="VND",
            proof_file=payment_image(),
        )
        PaymentIntent.objects.create(
            tournament_game=self.registration.tournament_game,
            registration=self.registration,
            reference="TNMT00000001",
            transfer_content="USEC ALP 123",
            amount="50000.00",
            currency="VND",
        )
        return older, newer

    def test_panel_shows_roster_identity(self):
        institution = Institution.objects.create(label="Trường ĐH KHTN")
        self.add_member(
            1,
            is_captain=True,
            last_name_snapshot="Nguyen",
            first_name_snapshot="Lan",
            date_of_birth_snapshot=date(2004, 3, 1),
            student_id_snapshot="21120001",
            institution=institution,
            gamer_tag_snapshot="lan#1",
        )
        self.add_member(2, gamer_tag_snapshot="solo#2", school_snapshot="Typed School")

        detail = self.client.get(self.change_url)

        self.assertContains(detail, 'id="registration-review"')
        for text in (
            "Nguyen Lan",
            "01/03/2004",
            "21120001",
            "Trường ĐH KHTN",
            "lan#1",
            "Typed School",
            "solo#2",
        ):
            self.assertContains(detail, text)

    def test_panel_shows_claimed_account(self):
        self.add_member(1, user=create_account(email="claimed@example.com"))

        self.assertContains(self.client.get(self.change_url), "claimed@example.com")

    def test_roster_needs_roster_view_permission(self):
        self.group.permissions.remove(
            Permission.objects.get(codename="view_registrationmember")
        )
        self.add_member(1, last_name_snapshot="Nguyen", student_id_snapshot="21120001")

        detail = self.client.get(self.change_url)

        self.assertContains(detail, 'id="registration-review"')
        self.assertNotContains(detail, "21120001")

    def test_transfer_content_needs_payment_reference_permission(self):
        self.grant("view_paymentattempt")
        _, newer = self.add_payment()

        detail = self.client.get(self.change_url)

        self.assertContains(detail, f'<img src="{newer.proof_file.url}"')
        self.assertNotContains(detail, "USEC ALP 123")

    def test_panel_shows_newest_payment_attempt_to_payment_viewers(self):
        self.grant("view_paymentattempt", "view_paymentintent")
        older, newer = self.add_payment()

        detail = self.client.get(self.change_url)

        self.assertContains(detail, f'<img src="{newer.proof_file.url}"')
        self.assertNotContains(detail, older.proof_file.url)
        self.assertContains(detail, "USEC ALP 123")
        self.assertContains(detail, "Pending")
        self.assertContains(
            detail,
            reverse("admin:registrations_paymentattempt_change", args=[newer.pk]),
        )

    def test_panel_hides_payment_evidence_without_payment_permission(self):
        _, newer = self.add_payment()

        detail = self.client.get(self.change_url)

        self.assertContains(detail, 'id="registration-review"')
        self.assertContains(detail, "50,000")
        self.assertNotContains(detail, newer.proof_file.url)
        self.assertNotContains(detail, "USEC ALP 123")
        self.assertNotContains(
            detail,
            reverse("admin:registrations_paymentattempt_change", args=[newer.pk]),
        )

    def test_panel_without_attempt_or_intent(self):
        self.grant("view_paymentattempt")

        self.assertContains(self.client.get(self.change_url), "No payment proof yet")

    def test_summary_shows_facebook_and_payment_deadline(self):
        due = timezone.now() + timedelta(hours=1)
        self.registration.contact_facebook_snapshot = "facebook.com/lan"
        self.registration.payment_due_at = due
        self.registration.save()

        page = self.client.get(self.change_url)
        self.assertContains(page, "Facebook: facebook.com/lan")
        self.assertContains(page, "Unpaid, pay by")
        self.assertNotContains(page, "Payment deadline passed")

        self.registration.payment_due_at = due - timedelta(hours=2)
        self.registration.save()
        self.assertContains(self.client.get(self.change_url), "Payment deadline passed")

        # The expiry job changes the status, but the reason must stay visible.
        self.registration.status = Registration.Status.EXPIRED
        self.registration.save()
        self.assertContains(self.client.get(self.change_url), "Payment deadline passed")

    def test_deadline_is_hidden_once_proof_is_submitted(self):
        self.registration.payment_due_at = timezone.now() - timedelta(hours=1)
        self.registration.save()
        self.add_payment()

        page = self.client.get(self.change_url)
        self.assertNotContains(page, "Unpaid, pay by")
        self.assertNotContains(page, "Payment deadline passed")

    def other_entry(self, tag, **fields):
        other = Registration.objects.create(
            tournament_game=self.registration.tournament_game,
            team_name="Team Beta",
            fee_amount_snapshot=0,
            fee_currency_snapshot="VND",
            **{"status": Registration.Status.SUBMITTED, **fields},
        )
        RegistrationMember.objects.create(
            registration=other,
            display_order=1,
            gamer_tag_snapshot=tag,
            school_snapshot="Another school",
        )
        return other

    def test_panel_warns_about_another_active_entry_with_the_same_gamer_tag(self):
        self.add_member(1, gamer_tag_snapshot="Lan #1")
        warning = "Same gamer tag in"
        self.other_entry("lan #2")
        self.other_entry("lan #1", status=Registration.Status.REJECTED)
        self.assertNotContains(self.client.get(self.change_url), warning)

        other = self.other_entry(" LAN\u200b  #1 ")
        page = self.client.get(self.change_url)
        self.assertContains(page, warning, count=1)
        self.assertContains(
            page, reverse("admin:registrations_registration_change", args=[other.pk])
        )

    def test_organizer_releases_one_gamer_tag(self):
        disputed = self.add_member(1, gamer_tag_snapshot="lan#1")
        kept = self.add_member(2, gamer_tag_snapshot="minh#2")
        url = reverse(
            "admin:registrations_registration_release_tag_detail",
            args=[self.registration.pk],
        )
        self.assertContains(self.client.get(self.change_url), url)
        self.assertContains(self.client.get(url), "lan#1")

        response = self.client.post(url, {"member": disputed.pk})
        self.assertEqual(response.status_code, 302)
        disputed.refresh_from_db()
        kept.refresh_from_db()
        self.assertTrue(disputed.tag_released)
        self.assertFalse(kept.tag_released)
        self.assertContains(self.client.get(self.change_url), "tag released")
        history = reverse(
            "admin:registrations_registration_history", args=[self.registration.pk]
        )
        self.assertContains(self.client.get(history), "Released gamer tag lan#1")

        other = self.other_entry("other#1")
        response = self.client.post(url, {"member": other.members.get().pk})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(other.members.get().tag_released)

        self.registration.status = Registration.Status.REJECTED
        self.registration.save()
        self.assertNotContains(self.client.get(self.change_url), url)

    def test_releasing_a_tag_needs_roster_view_permission(self):
        self.group.permissions.remove(
            Permission.objects.get(codename="view_registrationmember")
        )
        self.add_member(1, gamer_tag_snapshot="lan#1")
        url = reverse(
            "admin:registrations_registration_release_tag_detail",
            args=[self.registration.pk],
        )
        self.assertNotContains(self.client.get(self.change_url), url)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_panel_for_free_registration(self):
        self.registration.fee_amount_snapshot = 0
        self.registration.save(update_fields=("fee_amount_snapshot",))

        self.assertContains(self.client.get(self.change_url), "No fee")

    def test_panel_query_count_does_not_grow_with_roster(self):
        self.grant("view_paymentattempt")
        self.add_payment()
        institution = Institution.objects.create(label="HCMUS")
        self.add_member(1, institution=institution)
        self.client.get(self.change_url)  # warm session and content-type caches
        with CaptureQueriesContext(connection) as one:
            self.client.get(self.change_url)
        for order in range(2, 6):
            self.add_member(order, institution=institution)
        with CaptureQueriesContext(connection) as five:
            self.client.get(self.change_url)

        self.assertEqual(len(one), len(five))

    def test_approve_and_reject_do_not_look_the_same(self):
        self.grant("change_paymentattempt")
        request = RequestFactory().get(self.change_url)
        request.user = self.actor
        model_admin = RegistrationAdmin(Registration, AdminSite())

        variants = {
            item.method.original_function_name: item.variant
            for item in model_admin.get_actions_detail(request, self.registration.pk)
        }

        self.assertEqual(
            variants,
            {
                "approve_detail": ActionVariant.SUCCESS,
                "reject_detail": ActionVariant.DANGER,
                "release_tag_detail": ActionVariant.DEFAULT,
            },
        )

    def test_view_only_organizer_sees_panel_without_decisions(self):
        self.group.permissions.remove(
            Permission.objects.get(codename="change_registration")
        )
        self.registration.status = Registration.Status.SUBMITTED
        self.registration.save(update_fields=("status",))

        detail = self.client.get(self.change_url)

        self.assertContains(detail, 'id="registration-review"')
        self.assertNotContains(
            detail,
            reverse(
                "admin:registrations_registration_start_review_detail",
                args=[self.registration.pk],
            ),
        )

    def test_detail_keeps_collapsed_sections_and_drops_roster_and_payment_inlines(
        self,
    ):
        detail = self.client.get(self.change_url)

        self.assertContains(detail, "Private contact")
        self.assertNotContains(detail, "Roster (captain marked)")
        model_admin = RegistrationAdmin(Registration, AdminSite())
        self.assertEqual(model_admin.inlines, (RegistrationStatusEventInline,))
        self.assertTrue(
            all(
                "collapse" in options["classes"] for _, options in model_admin.fieldsets
            )
        )

    def test_list_keeps_review_columns_only(self):
        request = RequestFactory().get("/admin/")
        request.user = self.actor

        columns = [
            getattr(column, "__name__", column)
            for column in RegistrationAdmin(Registration, AdminSite()).get_list_display(
                request
            )
        ]

        self.assertEqual(
            columns,
            [
                "entry_name",
                "tournament_game",
                "responsible_name",
                "contact_phone_snapshot",
                "status",
                "submitted_at",
                "decision_links",
            ],
        )

    def test_team_name_links_to_the_registration(self):
        response = self.client.get(
            reverse("admin:registrations_registration_changelist")
        )

        self.assertRegex(
            response.content.decode(),
            rf'<a href="{re.escape(self.change_url)}"[^>]*><span[^>]*>Team Alpha</span></a>',
        )
        self.assertContains(response, 'id="registration-row-links"')
