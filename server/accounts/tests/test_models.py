from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase

from accounts.models import Institution
from accounts.tests.factories import create_account


class UserModelTests(TestCase):
    def test_email_is_the_login_identifier(self):
        user = create_account(
            email="captain@example.com",
            password="strong-password",
            first_name="Captain",
            last_name="Player",
        )

        self.assertEqual(get_user_model().USERNAME_FIELD, "email")
        self.assertEqual(user.email, "captain@example.com")
        self.assertTrue(user.check_password("strong-password"))

    def test_email_is_unique(self):
        create_account(
            email="same@example.com",
            password="strong-password",
            first_name="Same",
            last_name="User",
        )

        with self.assertRaises(IntegrityError), transaction.atomic():
            create_account(
                email="same@example.com",
                password="another-password",
                first_name="Same",
                last_name="User",
            )

    def test_create_user_requires_first_name(self):
        with self.assertRaises(ValueError):
            get_user_model().objects.create_user(
                email="player@example.com",
                password="strong-password",
                last_name="User",
            )

    def test_create_user_requires_last_name(self):
        with self.assertRaises(ValueError):
            get_user_model().objects.create_user(
                email="player@example.com",
                password="strong-password",
                first_name="Test",
            )

    def test_student_id_is_optional_for_staff_and_players(self):
        for is_staff in (True, False):
            for student_id in ("", "22120001"):
                with self.subTest(is_staff=is_staff, student_id=student_id):
                    user = get_user_model().objects.create_user(
                        email=f"{is_staff}-{student_id}@example.com",
                        password="strong-password",
                        first_name="Test",
                        last_name="User",
                        is_staff=is_staff,
                        student_id=student_id,
                    )
                    user.full_clean()


class InstitutionModelTests(TestCase):
    def test_renaming_updates_normalized_label_with_update_fields(self):
        institution = Institution.objects.create(
            label="Original Academy",
            source=Institution.Source.CUSTOM,
        )

        institution.label = "  Renamed Academy  "
        institution.save(update_fields=("label",))
        institution.refresh_from_db()

        self.assertEqual(institution.normalized_label, "renamed academy")
