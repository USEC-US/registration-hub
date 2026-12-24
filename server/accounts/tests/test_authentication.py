from django.test import Client, TestCase

from accounts.tests.factories import create_account

ME = "/api/account/me/"


class WebsiteSessionTests(TestCase):
    def setUp(self):
        self.user = create_account()
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.user)

    def rename(self, *, session_user, **headers):
        return self.client.patch(
            ME,
            {"first_name": "New"},
            content_type="application/json",
            headers={"X-Session-User": session_user, **headers},
        )

    def csrf_token(self):
        self.assertEqual(self.client.get("/api/auth/csrf/").status_code, 204)
        return self.client.cookies["csrftoken"].value

    def test_the_website_can_ask_who_is_signed_in(self):
        response = self.client.get(ME, headers={"X-Session-User": "any"})

        self.assertEqual(response.json()["id"], self.user.pk)

    def test_the_cookie_alone_does_not_sign_a_request_in(self):
        self.assertEqual(self.client.get(ME).status_code, 401)

    def test_an_ended_session_is_refused_even_where_guests_are_allowed(self):
        self.client.logout()
        response = self.client.post(
            "/api/registrations/submit/",
            {},
            content_type="application/json",
            headers={"X-Session-User": str(self.user.pk)},
        )

        self.assertEqual(response.status_code, 401)

    def test_a_page_loaded_for_someone_else_is_refused(self):
        response = self.rename(session_user=str(self.user.pk + 1))

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["detail"], "Your session changed. Please try again."
        )

    def test_changes_need_a_csrf_token(self):
        session_user = str(self.user.pk)
        self.assertEqual(self.rename(session_user=session_user).status_code, 403)

        response = self.rename(
            session_user=session_user, **{"X-CSRFToken": self.csrf_token()}
        )

        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "New")
