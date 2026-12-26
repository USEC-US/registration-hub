import unicodedata
from unittest.mock import patch

from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import Institution
from accounts.tests.factories import create_account
from accounts.views import InstitutionSearchThrottle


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

    def test_current_user_requires_authentication(self):
        response = self.client.get("/api/account/me/")

        # The website tells an ended session apart by the 401.
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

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

    def test_profile_rejects_invalid_institution_choices(self):
        catalogue = self.create_catalogue_institution()
        self.client.force_authenticate(user=create_account())
        for choice in (
            {"institution_id": catalogue.pk, "institution_label": "New Academy"},
            {"institution_id": 999999},
        ):
            with self.subTest(choice=choice):
                response = self.client.patch("/api/account/me/", choice, format="json")
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Institution.objects.filter(label="New Academy").exists())

    def test_profile_cannot_escalate_staff_or_superuser(self):
        user = create_account()
        self.client.force_authenticate(user=user)
        response = self.client.patch(
            "/api/account/me/", {"is_staff": True, "is_superuser": True}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        user.refresh_from_db()
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_throttles_cannot_be_bypassed_with_spoofed_xff(self):
        with patch.object(InstitutionSearchThrottle, "rate", "1/minute"):
            first = self.client.get(
                "/api/institutions/", HTTP_X_FORWARDED_FOR="198.51.100.1"
            )
            second = self.client.get(
                "/api/institutions/", HTTP_X_FORWARDED_FOR="198.51.100.2"
            )
        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(second.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
