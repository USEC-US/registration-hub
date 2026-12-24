from django.db import migrations, models
from django.db.models import Count
from django.db.models.functions import Lower


def lowercase_emails(apps, schema_editor):
    users = apps.get_model("accounts", "User").objects.using(
        schema_editor.connection.alias
    )
    with_lowered = users.annotate(lowered=Lower("email"))
    repeated = (
        with_lowered.values("lowered")
        .annotate(total=Count("pk"))
        .filter(total__gt=1)
        .values("lowered")
    )
    duplicates = with_lowered.filter(lowered__in=repeated).order_by("lowered", "pk")
    if ids := [str(pk) for pk in duplicates.values_list("pk", flat=True)]:
        # Which account to keep is a decision for staff: both may own registrations.
        raise RuntimeError(
            "Some accounts use the same email in different upper and lower case. "
            "Change or remove the extra ones, then migrate again. "
            f"User IDs: {', '.join(ids)}"
        )
    users.update(email=Lower("email"))


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0004_institution_enrichment"),
    ]

    operations = [
        migrations.RunPython(lowercase_emails, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="user",
            constraint=models.UniqueConstraint(
                Lower("email"),
                name="unique_user_email_any_case",
                violation_error_message="A user with this email already exists.",
            ),
        ),
    ]
