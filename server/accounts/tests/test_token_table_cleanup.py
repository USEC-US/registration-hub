from django.core.management import call_command
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder
from django.test import TransactionTestCase

from accounts.tests.factories import create_account

TABLES = {"token_blacklist_outstandingtoken", "token_blacklist_blacklistedtoken"}


class TokenTableCleanupTests(TransactionTestCase):
    def execute(self, sql, params=None):
        with connection.cursor() as cursor:
            cursor.execute(sql, params)

    def deploy_older_release(self, user):
        """Recreate what an older release's own `migrate` and sign-ins leave behind."""
        self.execute(
            "CREATE TABLE token_blacklist_outstandingtoken (id bigint PRIMARY KEY,"
            " user_id bigint REFERENCES accounts_user (id)"
            " DEFERRABLE INITIALLY DEFERRED)"
        )
        self.execute(
            "CREATE TABLE token_blacklist_blacklistedtoken (id bigint PRIMARY KEY,"
            " token_id bigint REFERENCES token_blacklist_outstandingtoken (id)"
            " DEFERRABLE INITIALLY DEFERRED)"
        )
        self.execute(
            "INSERT INTO token_blacklist_outstandingtoken VALUES (1, %s)", [user.pk]
        )
        self.execute("INSERT INTO token_blacklist_blacklistedtoken VALUES (1, 1)")
        self.execute(
            "INSERT INTO django_migrations (app, name, applied)"
            " VALUES ('token_blacklist', '0001_initial', now())"
        )

    def drop_tables(self):
        self.execute(f"DROP TABLE IF EXISTS {', '.join(sorted(TABLES))}")

    def test_upgrading_after_a_rollback_removes_the_token_tables(self):
        # This database already has every migration, as it would after a rollback.
        user = create_account()
        self.addCleanup(self.drop_tables)
        self.deploy_older_release(user)

        call_command("migrate", verbosity=0)

        self.assertFalse(TABLES & set(connection.introspection.table_names()))
        # Otherwise an older release would not create its tables again.
        applied = MigrationRecorder(connection).applied_migrations()
        self.assertNotIn("token_blacklist", {app for app, _ in applied})
        user.delete()
