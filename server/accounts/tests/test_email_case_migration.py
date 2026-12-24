from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

OLD = [("accounts", "0004_institution_enrichment")]
NEW = [("accounts", "0005_case_insensitive_email")]


class EmailCaseMigrationTests(TransactionTestCase):
    def setUp(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        executor.migrate(OLD)
        self.users = executor.loader.project_state(OLD).apps.get_model(
            "accounts", "User"
        )

        def restore():
            self.users.objects.all().delete()
            MigrationExecutor(connection).migrate(latest)

        self.addCleanup(restore)

    def _migrate(self):
        executor = MigrationExecutor(connection)
        executor.migrate(NEW)
        return executor.loader.project_state(NEW).apps.get_model("accounts", "User")

    def test_emails_are_lowercased_and_stay_unique_in_any_case(self):
        self.users.objects.create(email="Player@Example.com")

        users = self._migrate()

        self.assertEqual(users.objects.get().email, "player@example.com")
        with self.assertRaises(IntegrityError), transaction.atomic():
            users.objects.create(email="PLAYER@example.com")

    def test_duplicates_stop_the_migration_and_change_nothing(self):
        first = self.users.objects.create(email="Player@example.com")
        second = self.users.objects.create(email="player@example.com")

        with self.assertRaisesMessage(RuntimeError, f"{first.pk}, {second.pk}"):
            self._migrate()

        self.assertEqual(
            set(self.users.objects.values_list("email", flat=True)),
            {"Player@example.com", "player@example.com"},
        )
