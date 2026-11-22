from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0002_manual_otp_recipient")]
    operations = [
        migrations.AddField(
            model_name="manualotprequest", name="operator_sent_at",
            field=models.DateTimeField(null=True, blank=True),
        ),
        migrations.AddConstraint(
            model_name="manualotprequest",
            constraint=models.CheckConstraint(
                condition=models.Q(operator_sent_at__isnull=True) | (
                    models.Q(released_at__isnull=False)
                    & models.Q(operator_sent_at__gte=models.F("released_at"))
                ),
                name="accounts_manual_sent_after_release",
            ),
        ),
    ]
