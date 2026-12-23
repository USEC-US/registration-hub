from django.db import migrations, models
from django.db.models.functions import Ceil

import tournaments.models


def round_up_fees(apps, schema_editor):
    # A fraction cannot be transferred, so these divisions refused every registration.
    apps.get_model("tournaments", "TournamentGame").objects.update(
        fee_amount=Ceil("fee_amount")
    )


class Migration(migrations.Migration):
    dependencies = [
        ("tournaments", "0007_payment_reference_in_transfer_content"),
    ]

    operations = [
        migrations.AlterField(
            model_name="tournamentgame",
            name="fee_amount",
            field=models.DecimalField(
                decimal_places=2,
                max_digits=12,
                validators=[tournaments.models.validate_whole_amount],
            ),
        ),
        migrations.RunPython(round_up_fees, migrations.RunPython.noop),
    ]
