import os
import shutil
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from registrations.dev_seed import PLAYER_EMAIL, PLAYER_PASSWORD

REQUIRED_PASSWORDS = ("SEED_ORGANIZER_PASSWORD", "SEED_ADMIN_PASSWORD")


class Command(BaseCommand):
    help = "Wipe the database and uploaded media, then reseed the staging demo data."

    def handle(self, *args, **options):
        if os.environ.get("STAGING_RESET_ENABLED") != "true":
            raise CommandError(
                "reset_staging destroys all data and only runs when "
                "STAGING_RESET_ENABLED=true (set by compose.staging.yaml)."
            )
        missing = [name for name in REQUIRED_PASSWORDS if not os.environ.get(name)]
        if missing:
            raise CommandError(
                f"Set {', '.join(missing)}: staging is public, so the privileged "
                "seed accounts must not use the default passwords."
            )

        call_command("flush", interactive=False, verbosity=0)
        # The media directory is a mounted volume, so empty it instead of removing it.
        for child in Path(settings.MEDIA_ROOT).glob("*"):
            shutil.rmtree(child) if child.is_dir() else child.unlink()
        call_command(
            "seed_dev_data", allow_non_debug=True, stdout=StringIO(), verbosity=0
        )

        self.stdout.write(self.style.SUCCESS("Staging reset and reseeded."))
        self.stdout.write(f"Player login: {PLAYER_EMAIL} / {PLAYER_PASSWORD}")
