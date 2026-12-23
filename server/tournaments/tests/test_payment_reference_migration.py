from datetime import timedelta
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

OLD = [("tournaments", "0006_alter_tournamentgame_options")]
NEW = [("tournaments", "0008_whole_fee_amount")]


class PaymentReferenceMigrationTests(TransactionTestCase):
    def setUp(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        executor.migrate(OLD)
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        self.old = executor.loader.project_state(OLD).apps
        self.game = self.old.get_model("tournaments", "Game").objects.create(
            name="Game", slug="game"
        )

    def _tournament(self, slug, template, *, limit=100, fee="50000", roster=5):
        tournament = self.old.get_model("tournaments", "Tournament").objects.create(
            name="Giải đấu",
            slug=slug,
            transfer_content_template=template,
            transfer_content_limit=limit,
        )
        self.old.get_model("tournaments", "TournamentGame").objects.create(
            tournament=tournament,
            game=self.game,
            main_roster_size=roster,
            substitute_limit=0,
            registration_opens_at=timezone.now(),
            registration_closes_at=timezone.now() + timedelta(days=1),
            fee_amount=Decimal(fee),
        )

    def _migrate(self):
        executor = MigrationExecutor(connection)
        executor.migrate(NEW)
        return executor.loader.project_state(NEW).apps

    def test_only_templates_that_no_longer_fit_are_replaced(self):
        old_default = "{participant} thanh toan le phi {tournament_name}"
        self._tournament("default", old_default)
        self._tournament("fits", "{participant} Cup")
        # Reference, spaces and a five-letter tag take 21 of the characters.
        self._tournament("exact", "{participant} " + "x" * 19, limit=40)
        self._tournament("too-long", "{participant} " + "x" * 20, limit=40)
        self._tournament("free", "{participant} " + "x" * 20, limit=40, fee="0")
        # Solo in-game names can have 64 characters.
        self._tournament("solo", "{participant} " + "x" * 21, roster=1)
        self._tournament("name-too-long", "{tournament_name} " * 3, limit=40)

        tournaments = self._migrate().get_model("tournaments", "Tournament")

        self.assertEqual(
            dict(tournaments.objects.values_list("slug", "transfer_content_template")),
            {
                "default": "{participant}",
                "fits": "{participant} Cup",
                "exact": "{participant} " + "x" * 19,
                "too-long": "{participant}",
                "free": "{participant} " + "x" * 20,
                "solo": "{participant}",
                "name-too-long": "{participant}",
            },
        )

    def test_fractional_fees_are_rounded_up_to_whole_amounts(self):
        self._tournament("fraction", "{participant}", fee="50000.55")
        self._tournament("whole", "{participant}", fee="50000")

        divisions = self._migrate().get_model("tournaments", "TournamentGame")

        self.assertEqual(
            dict(divisions.objects.values_list("tournament__slug", "fee_amount")),
            {"fraction": Decimal(50001), "whole": Decimal(50000)},
        )
