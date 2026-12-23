from django.db import migrations, models

import tournaments.models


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
    ]
