import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


FORWARD = """
CREATE FUNCTION taxi_tariff_revision_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Taxi tariff revisions are immutable' USING ERRCODE = '23514';
END;
$$;
CREATE TRIGGER taxi_tariff_revision_immutable BEFORE UPDATE OR DELETE ON taxi_taxitariff
FOR EACH ROW EXECUTE FUNCTION taxi_tariff_revision_guard();

CREATE FUNCTION taxi_quote_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.order_id IS NOT NULL THEN
            RAISE EXCEPTION 'Consumed taxi quotes are retained' USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    IF (to_jsonb(NEW) - 'order_id') IS DISTINCT FROM (to_jsonb(OLD) - 'order_id')
       OR OLD.order_id IS NOT NULL OR NEW.order_id IS NULL THEN
        RAISE EXCEPTION 'Taxi quote may only be consumed once' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER taxi_quote_immutable BEFORE UPDATE OR DELETE ON taxi_taxiquote
FOR EACH ROW EXECUTE FUNCTION taxi_quote_guard();
"""
REVERSE = """
DROP TRIGGER taxi_quote_immutable ON taxi_taxiquote;
DROP FUNCTION taxi_quote_guard();
DROP TRIGGER taxi_tariff_revision_immutable ON taxi_taxitariff;
DROP FUNCTION taxi_tariff_revision_guard();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("taxi", "0002_immutable_trip_terms"),
        ("geo", "0001_initial"),
        ("catalog", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.AddField(model_name="taxidetails", name="pricing_snapshot", field=models.JSONField(default=dict)),
        migrations.CreateModel(name="TaxiTariff", fields=[
            ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ("version", models.PositiveIntegerField()), ("enabled", models.BooleanField(default=False)),
            ("rules", models.JSONField()), ("reason", models.CharField(max_length=500)),
            ("created_at", models.DateTimeField(auto_now_add=True)), ("command_key", models.UUIDField()),
            ("command_fingerprint", models.CharField(max_length=64)),
            ("city", models.ForeignKey(to="geo.city", on_delete=django.db.models.deletion.PROTECT)),
            ("category", models.ForeignKey(to="catalog.category", on_delete=django.db.models.deletion.PROTECT)),
            ("created_by", models.ForeignKey(to=settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.PROTECT)),
        ], options={"ordering": ("-version",), "constraints": [
            models.UniqueConstraint(fields=("city", "category", "version"), name="taxi_tariff_revision"),
            models.UniqueConstraint(fields=("city", "category", "created_by", "command_key"), name="taxi_tariff_command"),
            models.CheckConstraint(condition=models.Q(version__gte=1) & ~models.Q(reason=""), name="taxi_tariff_valid_revision"),
        ]}),
        migrations.CreateModel(name="TaxiQuote", fields=[
            ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ("route_signature", models.CharField(max_length=64)), ("snapshot", models.JSONField()),
            ("created_at", models.DateTimeField()), ("expires_at", models.DateTimeField()),
            ("client", models.ForeignKey(to=settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.PROTECT)),
            ("tariff", models.ForeignKey(to="taxi.taxitariff", on_delete=django.db.models.deletion.PROTECT)),
            ("order", models.OneToOneField(to="orders.order", on_delete=django.db.models.deletion.PROTECT,
                                          null=True, blank=True, related_name="fare_quote")),
        ], options={"constraints": [
            models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("created_at")), name="taxi_quote_expiry_valid"),
        ], "indexes": [models.Index(fields=("expires_at",), name="taxi_quote_expiry")]}),
        migrations.RunSQL(FORWARD, REVERSE),
    ]
