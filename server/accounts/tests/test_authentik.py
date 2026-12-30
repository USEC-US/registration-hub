import json
import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import jwt
import requests
from allauth.socialaccount.models import SocialAccount
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth import get_user_model
from django.db import DatabaseError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.signals import STAFF_SESSION_SECONDS
from accounts.tests.factories import create_account
from activity.models import ActivityEvent

ISSUER = "https://auth.example.com/application/o/hub"
LOGIN_URL = "/api/auth/oidc/authentik/login/"
CALLBACK_URL = f"{LOGIN_URL}callback/"
LOGOUT_URL = "/api/auth/oidc/authentik/logout/"
SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def signed(key=SIGNING_KEY, **claims):
    now = int(time.time())
    claims = {"iss": ISSUER, "aud": "client", "iat": now, "exp": now + 300, **claims}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "key-1"})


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
    def __init__(self, claims, sid="session-1"):
        self.claims = claims
        self.sid = sid
        self.token_request = None

    def request(self, method, url, **kwargs):
        if url.endswith("/.well-known/openid-configuration"):
            payload = {
                "issuer": ISSUER,
                "authorization_endpoint": f"{ISSUER}/authorize/",
                "token_endpoint": f"{ISSUER}/token/",
                "userinfo_endpoint": f"{ISSUER}/userinfo/",
                "jwks_uri": f"{ISSUER}/jwks/",
                "end_session_endpoint": f"{ISSUER}/end-session/",
                "token_endpoint_auth_methods_supported": ["client_secret_post"],
            }
        elif url.endswith("/token/"):
            self.token_request = kwargs["data"]
            payload = {
                "access_token": "token",
                "token_type": "Bearer",
                "id_token": signed(sub=self.claims["sub"], sid=self.sid),
            }
        elif url.endswith("/jwks/"):
            public_key = jwt.algorithms.RSAAlgorithm.to_jwk(
                SIGNING_KEY.public_key(), as_dict=True
            )
            payload = {"keys": [{**public_key, "kid": "key-1", "alg": "RS256"}]}
        else:
            payload = self.claims
        response = requests.Response()
        response.status_code = 200
        response.headers["content-type"] = "application/json"
        response._content = json.dumps(payload).encode()
        return response


@override_settings(
    SOCIALACCOUNT_PROVIDERS=PROVIDERS,
    WEBSITE_URL="http://localhost:5173",
    CSRF_TRUSTED_ORIGINS=["http://localhost:5173"],
)
class AuthentikSignInTests(TestCase):
    def sign_in(self, *, query="", next_url="/admin/", sid="session-1", **claims):
        """Run the whole browser flow against a fake Authentik."""
        claims = {
            "sub": "subject-1",
            "email": "Player@Example.com",
            "name": "Nguyễn Văn An",
            "given_name": "Nguyễn Văn An",
            "groups": [],
            **claims,
        }
        self.authentik = FakeAuthentik(claims, sid)
        with patch.object(
            requests.Session, "request", side_effect=self.authentik.request
        ):
            start = self.client.post(f"{LOGIN_URL}{query}", {"next": next_url})
            self.assertEqual(start.status_code, 302)
            self.authorize = parse_qs(urlsplit(start["Location"]).query)
            return self.client.get(
                CALLBACK_URL, {"code": "code", "state": self.authorize["state"][0]}
            )

    def assert_sent_back(self, response, error, path="/auth/sign-in", **query):
        """Players return to the website, which explains the code."""
        location = urlsplit(response["Location"])
        self.assertEqual(
            f"{location.scheme}://{location.netloc}", "http://localhost:5173"
        )
        self.assertEqual(location.path, path)
        self.assertEqual(
            {key: value for key, [value] in parse_qs(location.query).items()},
            {"error": error, **query},
        )
        self.assertNotIn("_auth_user_id", self.client.session)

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

    def test_names_follow_authentik_at_every_sign_in(self):
        self.sign_in()
        get_user_model().objects.update(is_superuser=True)

        self.sign_in(name="Trần Thị Bình", given_name="Trần Thị Bình")
        self.assertEqual(
            (self.user().last_name, self.user().first_name), ("Trần", "Thị Bình")
        )

        self.sign_in(given_name="Bình", family_name="Lê")
        self.assertEqual(
            (self.user().last_name, self.user().first_name), ("Lê", "Bình")
        )

    def test_a_missing_name_keeps_the_last_one(self):
        self.sign_in()
        self.sign_in(name="", given_name=None)

        self.assertEqual(
            (self.user().last_name, self.user().first_name), ("Nguyễn", "Văn An")
        )

    def test_a_very_long_name_does_not_block_sign_in(self):
        self.sign_in()
        self.sign_in(given_name="A" * 200, family_name="Lê")

        self.assertEqual(self.user().first_name, "A" * 150)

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
        self.assertEqual((admin.last_name, admin.first_name), ("Nguyễn", "Văn An"))

    def test_connecting_needs_a_signed_in_account(self):
        create_account(email="player@example.com")

        self.assert_refused(self.connect(), "Sign in with your password first")
        self.assertFalse(SocialAccount.objects.exists())

    def test_a_usec_account_belongs_to_one_account(self):
        self.sign_in()
        self.client = Client()
        other = create_account(email="other@example.com")
        self.client.force_login(other)
        self.connect()

        self.assertEqual(SocialAccount.objects.get().user, self.user())
        other.refresh_from_db()
        self.assertEqual(other.first_name, "Test")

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
            start = self.client.post(LOGIN_URL, {"next": "/admin/"})
        state = parse_qs(urlsplit(start["Location"]).query)["state"][0]

        self.assert_refused(
            self.client.get(CALLBACK_URL, {"error": "access_denied", "state": state}),
            "Sign-in was cancelled",
        )

    def test_a_forged_callback_is_refused(self):
        self.assert_sent_back(
            self.client.get(CALLBACK_URL, {"code": "code", "state": "forged"}),
            "failed",
        )

    def test_an_unreachable_authentik_shows_an_error(self):
        with patch.object(
            requests.Session, "request", side_effect=requests.ConnectionError
        ):
            self.assert_refused(
                self.client.post(LOGIN_URL, {"next": "/admin/"}), "Could not sign in"
            )
            self.assert_sent_back(
                self.client.post(LOGIN_URL, {"next": "/account/profile"}),
                "failed",
                redirect="/account/profile",
            )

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

    def signed_in(self, client=None):
        return "_auth_user_id" in (client or self.client).session

    def back_channel(self, *, key=SIGNING_KEY, **claims):
        """Authentik's server ends a session, without the user's browser."""
        claims = {
            "sub": "subject-1",
            "jti": "logout-1",
            "events": {"http://schemas.openid.net/event/backchannel-logout": {}},
            **claims,
        }
        with patch.object(
            requests.Session, "request", side_effect=self.authentik.request
        ):
            return Client(enforce_csrf_checks=True).post(
                f"{LOGOUT_URL}backchannel/", {"logout_token": signed(key, **claims)}
            )

    def test_authentik_can_end_one_session(self):
        self.sign_in(sid="session-1")
        phone, self.client = self.client, Client()
        self.sign_in(sid="session-2")

        self.assertEqual(self.back_channel(sid="session-1").status_code, 200)

        self.assertFalse(self.signed_in(phone))
        self.assertTrue(self.signed_in())

    def test_authentik_can_end_all_sessions(self):
        self.sign_in(sid="session-1")
        phone, self.client = self.client, Client()
        self.sign_in(sid="session-2")

        self.assertEqual(self.back_channel().status_code, 200)

        self.assertFalse(self.signed_in(phone))
        self.assertFalse(self.signed_in())

    def test_a_password_session_survives_authentik_ending_sessions(self):
        self.sign_in()
        local = Client()
        local.force_login(self.user())

        self.back_channel()

        self.assertFalse(self.signed_in())
        self.assertTrue(self.signed_in(local))

    def activity(self):
        return list(ActivityEvent.objects.order_by("pk").values_list("kind", flat=True))

    def website_logout(self):
        with patch.object(
            requests.Session, "request", side_effect=self.authentik.request
        ):
            self.client.post(reverse("website-logout"))

    def test_website_login_and_logout_are_recorded_once(self):
        self.sign_in()
        self.website_logout()

        self.assertEqual(self.activity(), ["login", "logout"])

    def test_sessions_ended_by_authentik_are_recorded_without_an_address(self):
        self.sign_in()
        self.back_channel()

        event = ActivityEvent.objects.latest("pk")
        self.assertEqual(
            (event.kind, event.email, event.ip),
            ("session_ended", self.user().email, None),
        )

    def test_authentik_can_end_sessions_when_recording_fails(self):
        self.sign_in()
        with (
            patch("activity.services.record_activity", side_effect=DatabaseError),
            self.assertLogs("django.request", "ERROR"),
        ):
            self.assertEqual(self.back_channel().status_code, 200)

        self.assertFalse(self.signed_in())

    def test_a_session_that_already_ended_is_not_recorded_again(self):
        self.sign_in()
        self.website_logout()
        self.back_channel()

        self.assertEqual(self.activity(), ["login", "logout"])

    def test_invalid_logout_tokens_end_nothing(self):
        self.sign_in()
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        for name, claims in {
            "wrong key": {"key": other_key},
            "other app": {"aud": "other"},
            "expired": {"exp": int(time.time()) - 3600},
            "not a logout token": {"events": {}},
        }.items():
            with self.subTest(name):
                self.assertEqual(self.back_channel(**claims).status_code, 400)
                self.assertTrue(self.signed_in())

    def test_admin_logout_also_signs_out_of_authentik(self):
        self.sign_in(groups=["USEC Organizers"])
        with patch.object(
            requests.Session, "request", side_effect=self.authentik.request
        ):
            response = self.client.post(reverse("admin:logout"))

        self.assertFalse(self.signed_in())
        location = urlsplit(response["Location"])
        self.assertEqual(
            f"{location.scheme}://{location.netloc}{location.path}",
            f"{ISSUER}/end-session/",
        )
        query = parse_qs(location.query)
        self.assertIn("id_token_hint", query)
        self.assertEqual(
            query["post_logout_redirect_uri"],
            [f"http://testserver{LOGOUT_URL}callback/"],
        )
        self.assertRedirects(
            self.client.get(f"{LOGOUT_URL}callback/", {"state": query["state"][0]}),
            "/admin/login/",
        )

    def test_admin_logout_works_while_authentik_is_down(self):
        self.sign_in(groups=["USEC Organizers"])
        with patch.object(
            requests.Session, "request", side_effect=requests.ConnectionError
        ):
            response = self.client.post(reverse("admin:logout"))

        self.assertLess(response.status_code, 400)
        self.assertFalse(self.signed_in())

    def test_password_logout_stays_local(self):
        self.client.force_login(create_account(is_staff=True, is_superuser=True))

        with patch.object(requests.Session, "request") as request:
            self.client.post(reverse("admin:logout"))

        request.assert_not_called()
        self.assertFalse(self.signed_in())

    def test_admin_logout_needs_post_and_a_csrf_token(self):
        self.sign_in(groups=["USEC Organizers"])
        self.assertEqual(self.client.get(reverse("admin:logout")).status_code, 405)

        self.client.handler.enforce_csrf_checks = True
        self.assertEqual(self.client.post(reverse("admin:logout")).status_code, 403)
        self.assertTrue(self.signed_in())

    def test_players_are_sent_back_to_the_website_with_the_reason(self):
        create_account(email="player@example.com")

        self.assert_sent_back(
            self.sign_in(next_url="http://localhost:5173/en/account/profile?a=1"),
            "email_taken",
            path="/en/auth/sign-in",
            redirect="/en/account/profile?a=1",
        )

    def test_website_sign_in_returns_to_the_website(self):
        response = self.sign_in(next_url="http://localhost:5173/account/profile")

        self.assertEqual(response["Location"], "http://localhost:5173/account/profile")

    def test_website_logout_goes_through_authentik(self):
        self.sign_in()
        with patch.object(
            requests.Session, "request", side_effect=self.authentik.request
        ):
            response = self.client.post(
                "/api/auth/session/logout/", {"next": "http://localhost:5173/en"}
            )

        self.assertFalse(self.signed_in())
        self.assertTrue(response["Location"].startswith(f"{ISSUER}/end-session/"))
        state = parse_qs(urlsplit(response["Location"]).query)["state"][0]
        back = self.client.get(f"{LOGOUT_URL}callback/", {"state": state})
        self.assertEqual(back["Location"], "http://localhost:5173/en")

    def test_website_logout_without_authentik_stays_on_the_website(self):
        for next_url, expected in (
            ("http://localhost:5173/en", "http://localhost:5173/en"),
            ("https://evil.example/", "http://localhost:5173"),
        ):
            with self.subTest(next_url=next_url):
                self.client.force_login(create_account(email=f"{len(next_url)}@a.vn"))
                response = self.client.post(
                    "/api/auth/session/logout/", {"next": next_url}
                )
                self.assertEqual(response["Location"], expected)
                self.assertFalse(self.signed_in())
