from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("payments", "0003_saved_card_descriptors")]
    operations = [migrations.CreateModel(name="HostedCheckout", fields=[
        ("intent", models.OneToOneField(to="payments.paymentintent", primary_key=True,
            serialize=False, on_delete=django.db.models.deletion.PROTECT)),
        ("session_id", models.CharField(max_length=128)),
        ("checkout_url", models.URLField(max_length=2048)),
        ("expires_at", models.DateTimeField()),
        ("created_at", models.DateTimeField(auto_now_add=True)),
    ])]
