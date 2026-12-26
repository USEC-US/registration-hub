from django.test import TestCase
from django.urls import reverse

from accounts.tests.factories import create_account

PASSWORD = "strong-password-123"
TOO_MANY = "Too many failed sign-in attempts"


class SignInLimitTests(TestCase):
    def setUp(self):
        create_account(email="organizer@example.com", password=PASSWORD, is_staff=True)

    def admin_sign_in(self, password, *, email="organizer@example.com", ip="10.0.0.1"):
        return self.client.post(
            reverse("admin:login"),
            {"username": email, "password": password},
            REMOTE_ADDR=ip,
        )

    def test_admin_refuses_even_the_right_password_after_ten_failures(self):
        for _attempt in range(10):
            self.assertNotContains(self.admin_sign_in("wrong"), TOO_MANY)

        self.assertContains(self.admin_sign_in(PASSWORD), TOO_MANY)

    def test_email_case_does_not_matter(self):
        response = self.admin_sign_in(PASSWORD, email="Organizer@Example.com")

        self.assertEqual(response.status_code, 302)

    def test_changing_the_email_case_does_not_reset_the_limit(self):
        for _attempt in range(10):
            self.admin_sign_in("wrong", email="ORGANIZER@example.com")

        self.assertContains(self.admin_sign_in(PASSWORD), TOO_MANY)

    def test_one_attacker_cannot_lock_the_owner_out_elsewhere(self):
        for _attempt in range(60):
            self.admin_sign_in("wrong", ip="10.0.0.66")

        self.assertEqual(self.admin_sign_in(PASSWORD, ip="10.0.0.1").status_code, 302)

    def test_many_addresses_still_reach_the_account_limit(self):
        for host in range(5):
            for _attempt in range(10):
                self.admin_sign_in("wrong", ip=f"10.0.1.{host}")

        self.assertContains(self.admin_sign_in(PASSWORD), TOO_MANY)

    def test_one_address_cannot_try_many_accounts(self):
        for number in range(100):
            self.admin_sign_in("wrong", email=f"nobody-{number}@example.com")

        self.assertContains(self.admin_sign_in(PASSWORD), TOO_MANY)

    def test_successful_sign_ins_are_not_counted(self):
        for _attempt in range(12):
            self.assertEqual(self.admin_sign_in(PASSWORD).status_code, 302)
