from django.contrib.postgres.operations import UnaccentExtension
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0005_case_insensitive_email"),
    ]

    operations = [UnaccentExtension()]
