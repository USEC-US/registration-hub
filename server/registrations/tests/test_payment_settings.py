from decimal import Decimal

from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from accounts.tests.factories import create_account
from registrations.admin import PaymentSettingsAdmin
from registrations.models import PaymentSettings
from registrations.payment_settings import require_payment_settings


def valid_settings(**overrides):
    values = {
        "enabled": True,
        "bank_name": "VietinBank",
        "bank_bin": "970415",
        "account_number": "0011001932418",
        "account_holder": "HCMUSEC",
        "payment_hold_minutes": 60,
    }
    values.update(overrides)
    return PaymentSettings(**values)


class PaymentSettingsValidationTests(TestCase):
    def test_disabled_blank_settings_are_valid_but_unavailable(self):
        settings = PaymentSettings()
        settings.full_clean()
        settings.save()

        with self.assertRaises(ValidationError):
            require_payment_settings(amount=Decimal(50000), currency="VND")

    def test_missing_settings_are_not_created_as_a_side_effect(self):
        with self.assertRaises(ValidationError):
            require_payment_settings(amount=Decimal(50000), currency="VND")

        self.assertEqual(PaymentSettings.objects.count(), 0)

    def test_enabled_settings_require_a_complete_supported_destination(self):
        for field in ("bank_name", "bank_bin", "account_number", "account_holder"):
            with self.subTest(field=field):
                settings = valid_settings(**{field: ""})
                with self.assertRaises(ValidationError) as error:
                    settings.full_clean()
                self.assertIn(field, error.exception.message_dict)
        for field, value in (
            ("bank_bin", "97041A"),
            ("account_number", "0011 0019"),
            ("account_number", "1" * 20),
        ):
            with self.subTest(field=field, value=value):
                settings = valid_settings(**{field: value})
                with self.assertRaises(ValidationError) as error:
                    settings.full_clean()
                self.assertIn(field, error.exception.message_dict)

    def test_singleton_identity_and_duration_are_database_constraints(self):
        valid_settings().save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            valid_settings(pk=2).save(force_insert=True)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PaymentSettings.objects.filter(pk=1).update(payment_hold_minutes=14)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PaymentSettings.objects.filter(pk=1).update(payment_hold_minutes=1441)

    def test_service_returns_enabled_settings_and_preserves_leading_zeroes(self):
        settings = valid_settings(account_number="00001234")
        settings.full_clean()
        settings.save()

        result = require_payment_settings(amount=Decimal(50000), currency="VND")

        self.assertEqual(result.pk, 1)
        self.assertEqual(result.account_number, "00001234")

    def test_service_rejects_unsupported_or_invalid_amounts(self):
        valid_settings().save()
        cases = (
            (Decimal(50000), "USD"),
            (Decimal(0), "VND"),
            (Decimal(-1), "VND"),
            (Decimal("1.5"), "VND"),
            (Decimal(10000000000000), "VND"),
        )
        for amount, currency in cases:
            with (
                self.subTest(amount=amount, currency=currency),
                self.assertRaises(ValidationError),
            ):
                require_payment_settings(amount=amount, currency=currency)


class PaymentSettingsAdminTests(TestCase):
    def setUp(self):
        self.admin = PaymentSettingsAdmin(PaymentSettings, AdminSite())
        self.factory = RequestFactory()

    def request_for(self, user):
        request = self.factory.get("/admin/registrations/paymentsettings/")
        request.user = user
        return request

    def user(self, email, *, organizer=False, superuser=False, permissions=()):
        user = create_account(
            email=email,
            password="strong-password",
            first_name="Payment",
            last_name="Editor",
            is_staff=True,
            is_superuser=superuser,
        )
        if organizer:
            group, _ = Group.objects.get_or_create(name="Organizers")
            user.groups.add(group)
        if permissions:
            user.user_permissions.add(
                *Permission.objects.filter(
                    content_type__app_label="registrations",
                    codename__in=permissions,
                )
            )
        return user

    def test_ordinary_staff_cannot_bypass_organizer_membership_with_permissions(self):
        user = self.user(
            "ordinary@example.com",
            permissions=(
                "add_paymentsettings",
                "change_paymentsettings",
                "view_paymentsettings",
            ),
        )
        request = self.request_for(user)

        self.assertFalse(self.admin.has_module_permission(request))
        self.assertFalse(self.admin.has_add_permission(request))
        self.assertFalse(self.admin.has_change_permission(request))
        self.assertFalse(self.admin.has_view_permission(request))

    def test_organizer_without_model_permission_cannot_edit_settings(self):
        request = self.request_for(self.user("limited@example.com", organizer=True))

        self.assertFalse(self.admin.has_add_permission(request))
        self.assertFalse(self.admin.has_change_permission(request))
        self.assertFalse(self.admin.has_view_permission(request))

    def test_organizer_can_only_view_even_with_leftover_edit_permissions(self):
        user = self.user(
            "authorized@example.com",
            organizer=True,
            permissions=(
                "add_paymentsettings",
                "change_paymentsettings",
                "view_paymentsettings",
            ),
        )
        request = self.request_for(user)

        self.assertFalse(self.admin.has_add_permission(request))
        self.assertFalse(self.admin.has_change_permission(request))
        self.assertTrue(self.admin.has_view_permission(request))
        self.assertFalse(self.admin.has_delete_permission(request))

    def test_superuser_can_create_once_and_change_but_not_delete(self):
        request = self.request_for(self.user("super@example.com", superuser=True))

        self.assertTrue(self.admin.has_add_permission(request))
        self.assertTrue(self.admin.has_change_permission(request))
        self.assertTrue(self.admin.has_view_permission(request))
        self.assertFalse(self.admin.has_delete_permission(request))
        valid_settings().save()
        self.assertFalse(self.admin.has_add_permission(request))


@override_settings(IN_APP_PAYMENTS_ENABLED=True)
class PaymentSettingsChangelistRedirectTests(TestCase):
    def setUp(self):
        self.url = reverse("admin:registrations_paymentsettings_changelist")
        self.client.force_login(
            create_account(
                email="payments-admin@example.com",
                is_staff=True,
                is_superuser=True,
            )
        )

    def test_changelist_redirects_to_the_single_settings_form(self):
        valid_settings().save()
        self.assertRedirects(
            self.client.get(self.url),
            reverse("admin:registrations_paymentsettings_change", args=[1]),
        )

    def test_changelist_redirects_to_add_when_no_settings_exist(self):
        self.assertRedirects(
            self.client.get(self.url),
            reverse("admin:registrations_paymentsettings_add"),
        )

    def test_staff_outside_organizers_is_still_refused(self):
        outsider = create_account(email="payments-outsider@example.com", is_staff=True)
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_view_only_user_without_settings_keeps_the_list(self):
        self.client.force_login(self.organizer())
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_organizer_sees_the_account_but_cannot_post_a_change(self):
        valid_settings().save()
        self.client.force_login(self.organizer())
        url = reverse("admin:registrations_paymentsettings_change", args=[1])

        page = self.client.get(url)
        self.assertContains(page, PaymentSettings.objects.get().account_number)
        self.assertNotContains(page, 'name="account_number"')
        self.assertEqual(
            self.client.post(url, {"account_number": "999"}).status_code, 403
        )

    def organizer(self):
        call_command("bootstrap_organizers", verbosity=0)
        user = create_account(email="payments-viewer@example.com", is_staff=True)
        user.groups.add(Group.objects.get(name="Organizers"))
        return user
