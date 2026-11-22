from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("audit", "0002_scoped_activity_export")]

    operations = [
        migrations.AddField(
            model_name="accesslog",
            name="purpose",
            field=models.CharField(blank=True, max_length=24),
        )
    ]
