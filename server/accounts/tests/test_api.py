import unicodedata
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.test.utils import ignore_warnings
from jwt.warnings import InsecureKeyLengthWarning
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import Institution
from accounts.tests.factories import create_account


@override_settings(ROOT_URLCONF="config.urls", DEBUG=True, TURNSTILE_SECRET_KEY="")
class AccountApiTests(APITestCase):
    def create_catalogue_institution(self, **overrides):
        fields = {
            "value": "227",
            "label": "University of Science",
            "normalized_label": "university of science",
            "code": "HCMUS",
            "short_name": "VNUHCM-US",
            "english_name": "University of Science",
            "type": "National university",
            "location": "Ho Chi Minh City",
            "source": Institution.Source.CATALOGUE,
            "review_status": Institution.ReviewStatus.VERIFIED,
        }
        fields.update(overrides)
        return Institution.objects.create(**fields)

    def registration_payload(self, **overrides):
        payload = {
            "email": "player@example.com",
            "password": "strong-password-123",
            "first_name": "Minh",
            "last_name": "Nguyen",
        }
        payload.update(overrides)
        return payload

    def test_institution_search_returns_catalogue_matches(self):
        catalogue = self.create_catalogue_institution()
        Institution.objects.create(
            label="Science Club",
            normalized_label="science club",
            source=Institution.Source.CUSTOM,
        )

        response = self.client.get("/api/institutions/?q=science")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["id"], catalogue.pk)
        self.assertEqual(response.data[0]["label"], "University of Science")
        self.assertEqual(response.data[0]["shortName"], "VNUHCM-US")
        self.assertEqual(response.data[0]["eng"], "University of Science")

    def test_institution_search_ignores_vietnamese_accents(self):
        science = Institution.objects.create(
            label="Trường Đại học Khoa học Tự nhiên",
            aliases=["Đại học Tổng hợp"],
            source=Institution.Source.CATALOGUE,
            review_status=Institution.ReviewStatus.VERIFIED,
        )
        for query in (
            "khoa hoc tu nhien",
            "dai hoc khoa",
            "Khoa học Tự nhiên",
            # Some keyboards send the accents as separate characters.
            unicodedata.normalize("NFD", "Đại học Khoa học"),
            "tong hop",
        ):
            with self.subTest(query=query):
                response = self.client.get("/api/institutions/", {"q": query})
                self.assertEqual([row["id"] for row in response.data], [science.pk])

    def test_signup_rejects_weak_passwords_without_creating_identity_records(self):
        for password in ("12345678", "password", "player@example.com", "MinhNguyen"):
            with self.subTest(password=password):
                response = self.client.post(
                    "/api/auth/register/",
                    self.registration_payload(
                        password=password, institution_label="New School"
                    ),
                    format="json",
                )
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("password", response.data)
                self.assertFalse(
                    get_user_model().objects.filter(email="player@example.com").exists()
                )
                self.assertFalse(
                    Institution.objects.filter(label="New School").exists()
                )

    def test_register_uses_catalogue_institution(self):
        institution = self.create_catalogue_institution()

        response = self.client.post(
            "/api/auth/register/",
            self.registration_payload(
                institution_id=institution.pk,
                turnstile_token="debug-token",
            ),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        user = get_user_model().objects.get(email="player@example.com")
        self.assertEqual(user.first_name, "Minh")
        self.assertEqual(user.last_name, "Nguyen")
        self.assertEqual(user.institution, institution)
        self.assertEqual(response.data["institution"]["id"], institution.pk)
        self.assertNotIn("password", response.data)

    def test_register_without_school_keeps_profile_unaffiliated(self):
        for index, choice in enumerate(({}, {"institution_label": ""})):
            with self.subTest(choice=choice):
                email = f"player-{index}@example.com"
                response = self.client.post(
                    "/api/auth/register/",
                    self.registration_payload(email=email, **choice),
                    format="json",
                )
                self.assertEqual(
                    response.status_code, status.HTTP_201_CREATED, response.data
                )
                self.assertIsNone(response.data["institution"])
                self.assertIsNone(
                    get_user_model().objects.get(email=email).institution_id
                )

    @override_settings(DEBUG=False, TURNSTILE_SECRET_KEY="")
    def test_register_requires_turnstile_outside_debug(self):
        response = self.client.post(
            "/api/auth/register/",
            self.registration_payload(institution_label="University of Science"),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("turnstile_token", response.data)

    @override_settings(DEBUG=False, TURNSTILE_SECRET_KEY="secret")
    def test_rejected_registration_does_not_create_a_custom_institution(self):
        user_count = get_user_model().objects.count()
        institution_count = Institution.objects.count()
        with patch("config.turnstile.urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = (
                b'{"success": false, "error-codes": ["invalid-input-response"]}'
            )
            response = self.client.post(
                "/api/auth/register/",
                self.registration_payload(
                    institution_label="Rejected Academy",
                    turnstile_token="invalid-token",
                ),
                format="json",
            )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(get_user_model().objects.count(), user_count)
        self.assertEqual(Institution.objects.count(), institution_count)

    @override_settings(DEBUG=True, TURNSTILE_SECRET_KEY="")
    def test_register_allows_debug_bypass_when_secret_missing(self):
        response = self.client.post(
            "/api/auth/register/",
            self.registration_payload(institution_label="University of Science"),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_register_creates_pending_custom_institution_without_exposing_private_fields(
        self,
    ):
        response = self.client.post(
            "/api/auth/register/",
            self.registration_payload(institution_label="New Academy"),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["institution"]["label"], "New Academy")
        self.assertNotIn("student_id", response.data)
        self.assertNotIn("source", response.data["institution"])
        self.assertNotIn("review_status", response.data["institution"])
        self.assertNotIn("normalized_label", response.data["institution"])

    def test_register_rejects_invalid_institution_choices(self):
        catalogue = self.create_catalogue_institution()
        invalid_choices = (
            {"institution_id": catalogue.pk, "institution_label": "New Academy"},
            {"institution_id": 999999},
        )

        for choice in invalid_choices:
            with self.subTest(choice=choice):
                response = self.client.post(
                    "/api/auth/register/",
                    self.registration_payload(
                        email=f"{len(choice)}@example.com", **choice
                    ),
                    format="json",
                )

                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_register_requires_first_and_last_name(self):
        response = self.client.post(
            "/api/auth/register/",
            {"email": "player@example.com", "password": "strong-password-123"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("first_name", response.data)
        self.assertIn("last_name", response.data)

    def test_register_rejects_duplicate_email(self):
        create_account(
            email="player@example.com",
            password="strong-password-123",
        )

        response = self.client.post(
            "/api/auth/register/",
            self.registration_payload(),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)

    def test_register_rejects_the_same_email_in_another_case(self):
        create_account(email="player@example.com", password="strong-password-123")

        response = self.client.post(
            "/api/auth/register/",
            {**self.registration_payload(), "email": "Player@Example.com"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)

    @ignore_warnings(category=InsecureKeyLengthWarning)
    def test_email_case_does_not_matter_at_sign_up_or_sign_in(self):
        created = self.client.post(
            "/api/auth/register/",
            {**self.registration_payload(), "email": "Player@Example.com"},
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        self.assertEqual(created.data["email"], "player@example.com")

        response = self.client.post(
            "/api/auth/token/",
            {
                "email": "PLAYER@example.com",
                "password": self.registration_payload()["password"],
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    @ignore_warnings(category=InsecureKeyLengthWarning)
    def test_token_endpoint_accepts_email_password(self):
        create_account(
            email="player@example.com",
            password="strong-password-123",
        )

        response = self.client.post(
            "/api/auth/token/",
            {"email": "player@example.com", "password": "strong-password-123"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)

    @ignore_warnings(category=InsecureKeyLengthWarning)
    @override_settings(DEBUG=False, TURNSTILE_SECRET_KEY="")
    def test_token_endpoint_requires_turnstile_outside_debug(self):
        create_account(
            email="player@example.com",
            password="strong-password-123",
        )

        response = self.client.post(
            "/api/auth/token/",
            {"email": "player@example.com", "password": "strong-password-123"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("turnstile_token", response.data)

    def test_current_user_requires_authentication(self):
        response = self.client.get("/api/account/me/")

        self.assertIn(
            response.status_code,
            {status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN},
        )

    def test_current_user_read_and_patch_institution_without_exposing_private_fields(
        self,
    ):
        catalogue = self.create_catalogue_institution()
        user = create_account(
            email="player@example.com",
            password="strong-password-123",
            first_name="Old",
            last_name="Name",
            institution=catalogue,
            is_staff=True,
            student_id="22120001",
        )
        self.client.force_authenticate(user=user)

        get_response = self.client.get("/api/account/me/")
        patch_response = self.client.patch(
            "/api/account/me/",
            {
                "first_name": "New",
                "last_name": "Changed",
                "institution_id": catalogue.pk,
                "email": "other@example.com",
            },
            format="json",
        )

        user.refresh_from_db()
        self.assertEqual(get_response.status_code, status.HTTP_200_OK)
        self.assertEqual(get_response.data["email"], "player@example.com")
        self.assertEqual(patch_response.status_code, status.HTTP_200_OK)
        self.assertEqual(user.email, "player@example.com")
        self.assertEqual(user.student_id, "22120001")
        # Names belong to Authentik.
        self.assertEqual(user.first_name, "Old")
        self.assertEqual(user.last_name, "Name")
        self.assertEqual(user.institution, catalogue)
        self.assertNotIn("student_id", get_response.data)
        self.assertNotIn("source", get_response.data["institution"])
        self.assertNotIn("review_status", get_response.data["institution"])
        self.assertNotIn("normalized_label", get_response.data["institution"])

        custom_patch_response = self.client.patch(
            "/api/account/me/",
            {"institution_label": "New Academy"},
            format="json",
        )
        user.refresh_from_db()

        self.assertEqual(custom_patch_response.status_code, status.HTTP_200_OK)
        self.assertEqual(user.email, "player@example.com")
        self.assertEqual(user.student_id, "22120001")
        self.assertEqual(user.institution.label, "New Academy")

    def test_profile_can_clear_school_without_changing_identity(self):
        school = self.create_catalogue_institution()
        user = create_account(
            email="player@example.com",
            password="strong-password-123",
            institution=school,
        )
        self.client.force_authenticate(user=user)
        response = self.client.patch(
            "/api/account/me/", {"institution_label": ""}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertIsNone(response.data["institution"])
        user.refresh_from_db()
        self.assertIsNone(user.institution_id)

    @override_settings(DEBUG=False, TURNSTILE_SECRET_KEY="secret")
    def test_register_checks_turnstile_before_duplicate_email_validation(self):
        create_account(
            email="player@example.com",
            password="strong-password-123",
        )
        response = self.client.post(
            "/api/auth/register/",
            self.registration_payload(email="player@example.com"),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("turnstile_token", response.data)
        self.assertNotIn("email", response.data)
        self.assertEqual(response["Cache-Control"], "private, no-store")

    @ignore_warnings(category=InsecureKeyLengthWarning)
    def test_auth_and_profile_responses_set_private_no_store_and_rotate_and_logout(
        self,
    ):
        user = create_account(
            email="player@example.com",
            password="strong-password-123",
        )
        token_resp = self.client.post(
            "/api/auth/token/",
            {"email": "player@example.com", "password": "strong-password-123"},
            format="json",
        )
        self.assertEqual(token_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(token_resp["Cache-Control"], "private, no-store")

        me_resp = self.client.get(
            "/api/account/me/",
            HTTP_AUTHORIZATION=f"Bearer {token_resp.data['access']}",
        )
        self.assertEqual(me_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(me_resp["Cache-Control"], "private, no-store")

        # Refresh rotates and blacklists the previous refresh token.
        refresh_resp = self.client.post(
            "/api/auth/token/refresh/",
            {"refresh": token_resp.data["refresh"]},
            format="json",
        )
        self.assertEqual(refresh_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(refresh_resp["Cache-Control"], "private, no-store")
        self.assertIn("refresh", refresh_resp.data)
        self.assertNotEqual(refresh_resp.data["refresh"], token_resp.data["refresh"])

        reused_resp = self.client.post(
            "/api/auth/token/refresh/",
            {"refresh": token_resp.data["refresh"]},
            format="json",
        )
        self.assertEqual(reused_resp.status_code, status.HTTP_401_UNAUTHORIZED)

        # Logout blacklists the active refresh token.
        logout_resp = self.client.post(
            "/api/auth/logout/",
            {"refresh": refresh_resp.data["refresh"]},
            format="json",
        )
        self.assertEqual(logout_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(logout_resp["Cache-Control"], "private, no-store")

        after_logout = self.client.post(
            "/api/auth/token/refresh/",
            {"refresh": refresh_resp.data["refresh"]},
            format="json",
        )
        self.assertEqual(after_logout.status_code, status.HTTP_401_UNAUTHORIZED)

        # Password change revokes existing access tokens (CHECK_REVOKE_TOKEN).
        user.set_password("another-strong-password-456")
        user.save()
        after_pw = self.client.get(
            "/api/account/me/",
            HTTP_AUTHORIZATION=f"Bearer {refresh_resp.data['access']}",
        )
        self.assertEqual(after_pw.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_register_and_profile_cannot_escalate_staff_or_superuser(self):
        reg = self.client.post(
            "/api/auth/register/",
            self.registration_payload(is_staff=True, is_superuser=True),
            format="json",
        )
        self.assertEqual(reg.status_code, status.HTTP_201_CREATED)
        user = get_user_model().objects.get(email="player@example.com")
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

        self.client.force_authenticate(user=user)
        patch_resp = self.client.patch(
            "/api/account/me/",
            {"first_name": "Updated", "is_staff": True, "is_superuser": True},
            format="json",
        )
        self.assertEqual(patch_resp.status_code, status.HTTP_200_OK)
        user.refresh_from_db()
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    @ignore_warnings(category=InsecureKeyLengthWarning)
    def test_auth_token_throttle_cannot_be_bypassed_with_spoofed_xff(self):
        from accounts.views import AuthTokenThrottle

        create_account(
            email="player@example.com",
            password="strong-password-123",
        )
        with patch.object(AuthTokenThrottle, "rate", "1/minute"):
            first = self.client.post(
                "/api/auth/token/",
                {"email": "player@example.com", "password": "strong-password-123"},
                format="json",
                HTTP_X_FORWARDED_FOR="198.51.100.1",
            )
            second = self.client.post(
                "/api/auth/token/",
                {"email": "player@example.com", "password": "strong-password-123"},
                format="json",
                HTTP_X_FORWARDED_FOR="198.51.100.2",
            )
        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(second.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
