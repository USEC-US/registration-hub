import os
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TransactionTestCase, override_settings

ENV = {
    "STAGING_RESET_ENABLED": "true",
    "SEED_ORGANIZER_PASSWORD": "org-secret",
    "SEED_ADMIN_PASSWORD": "admin-secret",
}


class ResetStagingTests(TransactionTestCase):
    def setUp(self):
        media = TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.media = Path(media.name)
        settings = override_settings(MEDIA_ROOT=media.name)
        settings.enable()
        self.addCleanup(settings.disable)

    def reset(self, env=ENV) -> str:
        output = StringIO()
        with patch.dict(os.environ, env, clear=False):
            call_command("reset_staging", stdout=output)
        return output.getvalue()

    def test_refuses_without_enable_flag(self):
        get_user_model().objects.create_user(
            email="tester@example.com",
            password="x",
            first_name="Tester",
            last_name="One",
        )
        with (
            patch.dict(os.environ, {"STAGING_RESET_ENABLED": ""}),
            self.assertRaisesMessage(CommandError, "STAGING_RESET_ENABLED"),
        ):
            call_command("reset_staging")
        self.assertTrue(
            get_user_model().objects.filter(email="tester@example.com").exists()
        )

    def test_refuses_without_privileged_passwords(self):
        env = {"STAGING_RESET_ENABLED": "true"}
        with patch.dict(os.environ, env, clear=False):
            os.environ.pop("SEED_ADMIN_PASSWORD", None)
            os.environ.pop("SEED_ORGANIZER_PASSWORD", None)
            with self.assertRaisesMessage(CommandError, "SEED_ADMIN_PASSWORD"):
                call_command("reset_staging")

    def test_wipes_data_and_media_then_reseeds_with_env_passwords(self):
        users = get_user_model().objects
        users.create_user(
            email="tester@example.com",
            password="x",
            first_name="Tester",
            last_name="One",
        )
        (self.media / "old").mkdir()
        (self.media / "old" / "proof.png").write_bytes(b"x")

        output = self.reset()

        self.assertFalse(users.filter(email="tester@example.com").exists())
        self.assertFalse(
            (self.media / "old").exists()
        )  # the seed re-creates its own files
        self.assertTrue(
            users.get(email="admin@email.com").check_password("admin-secret")
        )
        self.assertTrue(
            users.get(email="organizer@email.com").check_password("org-secret")
        )
        self.assertTrue(
            users.get(email="player@email.com").check_password("player@123")
        )
        self.assertIn("player@email.com / player@123", output)
        self.assertNotIn("admin-secret", output)
        self.assertNotIn("org-secret", output)
