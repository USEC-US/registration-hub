from unittest.mock import patch

from django.test import TestCase
from django.test.utils import ignore_warnings
from django.urls import reverse
from jwt.warnings import InsecureKeyLengthWarning

from accounts.tests.factories import create_account

PASSWORD = "strong-password-123"
TOO_MANY = "Too many failed sign-in attempts"


@patch("accounts.views.require_turnstile")
@ignore_warnings(category=InsecureKeyLengthWarning)
class SignInLimitTests(TestCase):
    def setUp(self):
        create_account(email="organizer@example.com", password=PASSWORD, is_staff=True)

    def admin_sign_in(self, password, *, email="organizer@example.com", ip="10.0.0.1"):
        return self.client.post(
            reverse("admin:login"),
            {"username": email, "password": password},
            REMOTE_ADDR=ip,
        )

    def player_sign_in(self, password, *, email="organizer@example.com", ip="10.0.0.1"):
        return self.client.post(
            "/api/auth/token/",
            {"email": email, "password": password},
            content_type="application/json",
            REMOTE_ADDR=ip,
        )

    def test_admin_refuses_even_the_right_password_after_ten_failures(self, _):
        for _attempt in range(10):
            self.assertNotContains(self.admin_sign_in("wrong"), TOO_MANY)

        self.assertContains(self.admin_sign_in(PASSWORD), TOO_MANY)

    def test_player_and_admin_sign_in_share_one_limit(self, _):
        for _attempt in range(10):
            self.assertEqual(self.player_sign_in("wrong").status_code, 401)

        response = self.player_sign_in(PASSWORD)
        self.assertEqual(response.status_code, 400)
        self.assertIn(TOO_MANY, response.json()["non_field_errors"][0])
        self.assertContains(self.admin_sign_in(PASSWORD), TOO_MANY)

    def test_changing_the_email_case_does_not_reset_the_limit(self, _):
        for _attempt in range(10):
            self.admin_sign_in("wrong", email="ORGANIZER@example.com")

        self.assertContains(self.admin_sign_in(PASSWORD), TOO_MANY)

    def test_one_attacker_cannot_lock_the_owner_out_elsewhere(self, _):
        for _attempt in range(60):
            self.admin_sign_in("wrong", ip="10.0.0.66")

        self.assertEqual(self.admin_sign_in(PASSWORD, ip="10.0.0.1").status_code, 302)

    def test_many_addresses_still_reach_the_account_limit(self, _):
        for host in range(5):
            for _attempt in range(10):
                self.admin_sign_in("wrong", ip=f"10.0.1.{host}")

        self.assertContains(self.admin_sign_in(PASSWORD), TOO_MANY)

    def test_one_address_cannot_try_many_accounts(self, _):
        for number in range(100):
            self.admin_sign_in("wrong", email=f"nobody-{number}@example.com")

        self.assertContains(self.admin_sign_in(PASSWORD), TOO_MANY)

    def test_successful_sign_ins_are_not_counted(self, _):
        for _attempt in range(12):
            self.assertEqual(self.player_sign_in(PASSWORD).status_code, 200)
