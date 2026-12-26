from django.db import migrations


class Migration(migrations.Migration):
    """Remove what djangorestframework-simplejwt left behind.

    Its tables still reference users, so deleting a user who once had a token would fail.
    Forgetting its migrations lets an older release create the tables again.
    """

    dependencies = [("accounts", "0006_unaccent_extension")]

    operations = [
        migrations.RunSQL(
            [
                "DROP TABLE IF EXISTS token_blacklist_blacklistedtoken",
                "DROP TABLE IF EXISTS token_blacklist_outstandingtoken",
                "DELETE FROM django_migrations WHERE app = 'token_blacklist'",
            ],
            migrations.RunSQL.noop,
        ),
    ]
