from django.test import Client, TestCase

from accounts.tests.factories import create_account

ME = "/api/account/me/"


class WebsiteSessionTests(TestCase):
    def setUp(self):
        self.user = create_account()
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.user)

    def change_school(self, *, session_user, **headers):
        return self.client.patch(
            ME,
            {"institution_label": "New School"},
            content_type="application/json",
            headers={"X-Session-User": session_user, **headers},
        )

    def csrf_token(self):
        self.assertEqual(self.client.get("/api/auth/csrf/").status_code, 204)
        return self.client.cookies["csrftoken"].value

    def test_the_website_can_ask_who_is_signed_in(self):
        response = self.client.get(ME, headers={"X-Session-User": "any"})

        self.assertEqual(response.json()["id"], self.user.pk)

    def test_asking_while_signed_out_is_not_an_error(self):
        # SWAG's fail2ban counts every 401 towards a ban of the whole IP address.
        self.client.logout()
        response = self.client.get(ME, headers={"X-Session-User": "any"})

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_other_signed_out_requests_are_still_refused(self):
        token = self.csrf_token()
        self.client.logout()

        for session_user in ("any", str(self.user.pk)):
            with self.subTest(session_user=session_user):
                response = self.change_school(
                    session_user=session_user, **{"X-CSRFToken": token}
                )
                self.assertEqual(response.status_code, 401)
        self.assertEqual(
            self.client.get(
                ME, headers={"X-Session-User": str(self.user.pk)}
            ).status_code,
            401,
        )

    def test_passwords_and_tokens_have_no_api(self):
        for path in ("register", "token", "token/refresh", "logout"):
            with self.subTest(path=path):
                self.assertEqual(
                    self.client.post(f"/api/auth/{path}/").status_code, 404
                )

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
        response = self.change_school(session_user=str(self.user.pk + 1))

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["detail"], "Your session changed. Please try again."
        )

    def test_changes_need_a_csrf_token(self):
        session_user = str(self.user.pk)
        self.assertEqual(self.change_school(session_user=session_user).status_code, 403)

        response = self.change_school(
            session_user=session_user, **{"X-CSRFToken": self.csrf_token()}
        )

        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.institution.label, "New School")
