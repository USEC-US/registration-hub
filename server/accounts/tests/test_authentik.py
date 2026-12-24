import json
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests
from allauth.socialaccount.models import SocialAccount
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.signals import STAFF_SESSION_SECONDS
from accounts.tests.factories import create_account

ISSUER = "https://auth.example.com/application/o/hub"
LOGIN_URL = "/api/auth/oidc/authentik/login/"
CALLBACK_URL = f"{LOGIN_URL}callback/"
PROVIDERS = {
    "openid_connect": {
        "OAUTH_PKCE_ENABLED": True,
        "APPS": [
            {
                "provider_id": "authentik",
                "name": "USEC account",
                "client_id": "client",
                "secret": "secret",
                "settings": {"server_url": ISSUER},
            }
        ],
    }
}


class FakeAuthentik:
    def __init__(self, claims):
        self.claims = claims
        self.token_request = None

    def request(self, method, url, **kwargs):
        if url.endswith("/.well-known/openid-configuration"):
            payload = {
                "issuer": ISSUER,
                "authorization_endpoint": f"{ISSUER}/authorize/",
                "token_endpoint": f"{ISSUER}/token/",
                "userinfo_endpoint": f"{ISSUER}/userinfo/",
                "jwks_uri": f"{ISSUER}/jwks/",
                "token_endpoint_auth_methods_supported": ["client_secret_post"],
            }
        elif url.endswith("/token/"):
            self.token_request = kwargs["data"]
            payload = {"access_token": "token", "token_type": "Bearer"}
        else:
            payload = self.claims
        response = requests.Response()
        response.status_code = 200
        response.headers["content-type"] = "application/json"
        response._content = json.dumps(payload).encode()
        return response


@override_settings(SOCIALACCOUNT_PROVIDERS=PROVIDERS)
class AuthentikSignInTests(TestCase):
    def sign_in(self, *, query="", next_url="/admin/", **claims):
        """Run the whole browser flow against a fake Authentik."""
        claims = {
            "sub": "subject-1",
            "email": "Player@Example.com",
            "name": "Nguyễn Văn An",
            "given_name": "Nguyễn Văn An",
            "groups": [],
            **claims,
        }
        self.authentik = FakeAuthentik(claims)
        with patch.object(
            requests.Session, "request", side_effect=self.authentik.request
        ):
            start = self.client.post(f"{LOGIN_URL}{query}", {"next": next_url})
            self.assertEqual(start.status_code, 302)
            self.authorize = parse_qs(urlsplit(start["Location"]).query)
            return self.client.get(
                CALLBACK_URL, {"code": "code", "state": self.authorize["state"][0]}
            )

    def assert_refused(self, response, message):
        self.assertRedirects(
            response, reverse("admin:login"), fetch_redirect_response=False
        )
        self.assertContains(self.client.get(response["Location"]), message)
        self.assertNotIn("_auth_user_id", self.client.session)

    def user(self):
        return get_user_model().objects.get(email="player@example.com")

    def test_first_sign_in_creates_a_player(self):
        response = self.sign_in(next_url="/somewhere")

        self.assertRedirects(response, "/somewhere", fetch_redirect_response=False)
        user = self.user()
        self.assertEqual((user.last_name, user.first_name), ("Nguyễn", "Văn An"))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(self.client.session["_auth_user_id"], str(user.pk))

    def test_uses_pkce_and_the_documented_callback(self):
        self.sign_in()

        self.assertEqual(self.authorize["code_challenge_method"], ["S256"])
        self.assertEqual(
            self.authorize["redirect_uri"], [f"http://testserver{CALLBACK_URL}"]
        )
        self.assertIn("code_verifier", self.authentik.token_request)

    def test_a_separate_family_name_is_kept(self):
        self.sign_in(given_name="An", family_name="Tran")

        self.assertEqual(
            (self.user().last_name, self.user().first_name), ("Tran", "An")
        )

    def test_accounts_follow_the_subject_not_the_email(self):
        self.sign_in()
        user = self.user()
        self.sign_in(email="changed@example.com")

        self.assertEqual(SocialAccount.objects.get().user, user)
        self.assertEqual(get_user_model().objects.count(), 1)

    def test_organizer_access_follows_the_authentik_group(self):
        self.sign_in(groups=["USEC Organizers", "Other"])
        user = self.user()
        self.assertTrue(user.is_staff)
        self.assertTrue(user.groups.filter(name="Organizers").exists())
        self.assertEqual(self.client.session.get_expiry_age(), STAFF_SESSION_SECONDS)

        self.sign_in(groups=["Other"])
        user = self.user()
        self.assertFalse(user.is_staff)
        self.assertFalse(user.groups.exists())
        self.assertGreater(self.client.session.get_expiry_age(), STAFF_SESSION_SECONDS)

    def test_a_missing_groups_claim_removes_access(self):
        self.sign_in(groups=["USEC Organizers"])
        self.sign_in(groups=None)

        self.assertFalse(self.user().is_staff)

    def test_superusers_are_not_changed(self):
        self.sign_in()
        get_user_model().objects.update(is_staff=True, is_superuser=True)
        self.sign_in()

        self.assertTrue(self.user().is_staff)
        self.assertTrue(self.user().is_superuser)

    def test_an_existing_email_is_never_linked(self):
        create_account(email="player@example.com", is_staff=True, is_superuser=True)

        self.assert_refused(
            self.sign_in(email_verified=True), "already uses your email"
        )
        self.assertFalse(SocialAccount.objects.exists())

    def test_a_missing_email_is_refused(self):
        self.assert_refused(self.sign_in(email=""), "has no email address")
        self.assertFalse(get_user_model().objects.exists())

    def test_a_disabled_account_is_refused(self):
        self.sign_in()
        get_user_model().objects.update(is_active=False)
        self.client = Client()

        self.assert_refused(self.sign_in(), "account is disabled")

    def connect(self, **claims):
        return self.sign_in(query="?process=connect", next_url="", **claims)

    def test_connecting_lets_both_sign_ins_open_the_same_account(self):
        admin = create_account(
            email="player@example.com",
            password="strong-password",
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_login(admin)
        self.assertContains(self.client.get("/admin/"), "Connect USEC account")

        self.assertRedirects(self.connect(), "/admin/", fetch_redirect_response=False)

        self.assertNotContains(self.client.get("/admin/"), "Connect USEC account")
        self.client = Client()
        self.sign_in()
        self.assertEqual(self.client.session["_auth_user_id"], str(admin.pk))
        self.assertEqual(get_user_model().objects.count(), 1)
        admin.refresh_from_db()
        self.assertTrue(admin.is_superuser)
        self.assertTrue(admin.check_password("strong-password"))
        self.assertEqual(admin.email, "player@example.com")

    def test_connecting_needs_a_signed_in_account(self):
        create_account(email="player@example.com")

        self.assert_refused(self.connect(), "Sign in with your password first")
        self.assertFalse(SocialAccount.objects.exists())

    def test_a_usec_account_belongs_to_one_account(self):
        self.sign_in()
        self.client = Client()
        self.client.force_login(create_account(email="other@example.com"))
        self.connect()

        self.assertEqual(SocialAccount.objects.get().user, self.user())

    def test_an_account_connects_to_one_usec_account(self):
        self.client.force_login(create_account(email="local@example.com"))
        self.connect()
        self.connect(sub="subject-2", email="second@example.com")

        self.assertEqual(SocialAccount.objects.get().uid, "subject-1")

    def test_a_cancelled_sign_in_is_explained(self):
        self.sign_in()
        self.client.logout()
        with patch.object(
            requests.Session, "request", side_effect=self.authentik.request
        ):
            start = self.client.post(LOGIN_URL)
        state = parse_qs(urlsplit(start["Location"]).query)["state"][0]

        self.assert_refused(
            self.client.get(CALLBACK_URL, {"error": "access_denied", "state": state}),
            "Sign-in was cancelled",
        )

    def test_a_forged_callback_is_refused(self):
        self.assert_refused(
            self.client.get(CALLBACK_URL, {"code": "code", "state": "forged"}),
            "Could not sign in",
        )

    def test_an_unreachable_authentik_shows_an_error(self):
        with patch.object(
            requests.Session, "request", side_effect=requests.ConnectionError
        ):
            self.assert_refused(self.client.post(LOGIN_URL), "Could not sign in")

    def test_other_sites_are_not_redirect_targets(self):
        response = self.sign_in(next_url="https://evil.example/")

        self.assertEqual(response["Location"], "/admin/")

    def test_starting_sign_in_needs_a_csrf_token(self):
        client = Client(enforce_csrf_checks=True)

        self.assertEqual(client.post(LOGIN_URL).status_code, 403)
        self.assertEqual(client.get(LOGIN_URL).status_code, 200)

    def test_admin_login_offers_authentik_and_keeps_the_next_page(self):
        response = self.client.get("/admin/login/?next=/admin/tournaments/")

        self.assertContains(response, "Sign in with USEC account")
        self.assertContains(response, "next=%2Fadmin%2Ftournaments%2F")

    @override_settings(SOCIALACCOUNT_PROVIDERS={"openid_connect": {"APPS": []}})
    def test_without_configuration_only_password_sign_in_is_offered(self):
        self.assertNotContains(self.client.get("/admin/login/"), "USEC account")
        self.assertEqual(self.client.post(LOGIN_URL).status_code, 404)
