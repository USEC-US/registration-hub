from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class PaymentReferenceMigrationTests(TransactionTestCase):
    def test_only_the_old_default_template_is_replaced(self):
        old = [("tournaments", "0006_alter_tournamentgame_options")]
        new = [("tournaments", "0007_payment_reference_in_transfer_content")]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        executor.migrate(old)
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        old_model = executor.loader.project_state(old).apps.get_model(
            "tournaments", "Tournament"
        )
        old_model.objects.create(name="Default", slug="default")
        old_model.objects.create(
            name="Custom", slug="custom", transfer_content_template="{participant} Cup"
        )

        executor = MigrationExecutor(connection)
        executor.migrate(new)
        new_model = executor.loader.project_state(new).apps.get_model(
            "tournaments", "Tournament"
        )
        self.assertEqual(
            dict(new_model.objects.values_list("slug", "transfer_content_template")),
            {"default": "{participant}", "custom": "{participant} Cup"},
        )
