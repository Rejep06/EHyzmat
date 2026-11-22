from datetime import timedelta
from uuid import UUID

from django.db import migrations

CONFIG_ID = UUID("00000000-0000-0000-0000-000000000001")


def backfill(apps, schema_editor):
    db = schema_editor.connection.alias
    plans = apps.get_model("billing", "Plan")
    plans.objects.using(db).bulk_create(
        [
            plans(code=code)
            for code in ("CLIENT_FREE", "CLIENT_PRO", "EXECUTOR_STANDARD", "EXECUTOR_PRO")
        ],
        ignore_conflicts=True,
    )
    for name in ("BillingConfiguration", "JobBoardPolicyVersion"):
        apps.get_model("billing", name).objects.using(db).get_or_create(pk=CONFIG_ID)

    profiles = apps.get_model("executors", "ExecutorProfile").objects.using(db)
    trials = apps.get_model("billing", "TrialGrant")
    batch = []
    for user_id, starts_at in (
        profiles.filter(first_service_activated_at__isnull=False)
        .values_list("user_id", "first_service_activated_at")
        .iterator(chunk_size=1000)
    ):
        batch.append(
            trials(user_id=user_id, starts_at=starts_at, ends_at=starts_at + timedelta(days=14))
        )
        if len(batch) >= 1000:
            trials.objects.using(db).bulk_create(batch, ignore_conflicts=True)
            batch.clear()
    trials.objects.using(db).bulk_create(batch, ignore_conflicts=True)


INSTALL = """
CREATE FUNCTION billing_guard_fixed_record() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'billing history is immutable' USING ERRCODE = 'check_violation';
END
$$ LANGUAGE plpgsql;

CREATE TRIGGER billing_trial_immutable BEFORE UPDATE OR DELETE ON billing_trialgrant
    FOR EACH ROW EXECUTE FUNCTION billing_guard_fixed_record();
CREATE TRIGGER billing_grace_immutable BEFORE UPDATE OR DELETE ON billing_migrationgracegrant
    FOR EACH ROW EXECUTE FUNCTION billing_guard_fixed_record();
CREATE TRIGGER billing_manual_immutable BEFORE UPDATE OR DELETE ON billing_manualaccessgrant
    FOR EACH ROW EXECUTE FUNCTION billing_guard_fixed_record();

CREATE FUNCTION billing_guard_plan_version() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'APPROVED' THEN
        RAISE EXCEPTION 'approved plan version is immutable' USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    IF (NEW.plan_id, NEW.number, NEW.price_minor, NEW.duration_days, NEW.currency, NEW.created_at)
       IS DISTINCT FROM
       (OLD.plan_id, OLD.number, OLD.price_minor, OLD.duration_days, OLD.currency, OLD.created_at)
    THEN
        RAISE EXCEPTION 'create a new version to change plan terms'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;

CREATE TRIGGER billing_plan_version_immutable BEFORE UPDATE OR DELETE ON billing_planversion
    FOR EACH ROW EXECUTE FUNCTION billing_guard_plan_version();

CREATE FUNCTION billing_guard_subscription_period() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL THEN
        RAISE EXCEPTION 'confirmed period history is immutable' USING ERRCODE = 'check_violation';
    END IF;
    IF (NEW.id, NEW.user_id, NEW.plan_version_id, NEW.payment_reference, NEW.is_test,
        NEW.starts_at, NEW.ends_at) IS DISTINCT FROM
       (OLD.id, OLD.user_id, OLD.plan_version_id, OLD.payment_reference, OLD.is_test,
        OLD.starts_at, OLD.ends_at)
    THEN
        RAISE EXCEPTION 'confirmed period terms are immutable' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;

CREATE TRIGGER billing_subscription_period_immutable
    BEFORE UPDATE OR DELETE ON billing_subscriptionperiod
    FOR EACH ROW EXECUTE FUNCTION billing_guard_subscription_period();

CREATE FUNCTION billing_guard_entitlement_grant() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL THEN
        RAISE EXCEPTION 'entitlement history is immutable' USING ERRCODE = 'check_violation';
    END IF;
    IF (NEW.id, NEW.user_id, NEW.plan_id, NEW.starts_at, NEW.ends_at) IS DISTINCT FROM
       (OLD.id, OLD.user_id, OLD.plan_id, OLD.starts_at, OLD.ends_at)
       OR NEW.version <> OLD.version + 1
    THEN
        RAISE EXCEPTION 'entitlement terms are immutable' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;

CREATE TRIGGER billing_entitlement_grant_immutable
    BEFORE UPDATE OR DELETE ON billing_entitlementgrant
    FOR EACH ROW EXECUTE FUNCTION billing_guard_entitlement_grant();
"""

REMOVE = """
DROP TRIGGER IF EXISTS billing_entitlement_grant_immutable ON billing_entitlementgrant;
DROP FUNCTION IF EXISTS billing_guard_entitlement_grant();
DROP TRIGGER IF EXISTS billing_subscription_period_immutable ON billing_subscriptionperiod;
DROP FUNCTION IF EXISTS billing_guard_subscription_period();
DROP TRIGGER IF EXISTS billing_plan_version_immutable ON billing_planversion;
DROP FUNCTION IF EXISTS billing_guard_plan_version();
DROP TRIGGER IF EXISTS billing_manual_immutable ON billing_manualaccessgrant;
DROP TRIGGER IF EXISTS billing_grace_immutable ON billing_migrationgracegrant;
DROP TRIGGER IF EXISTS billing_trial_immutable ON billing_trialgrant;
DROP FUNCTION IF EXISTS billing_guard_fixed_record();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0001_initial"),
        ("executors", "0002_vehicle_luggage_capacity_vehicle_passenger_capacity_and_more"),
    ]
    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
        migrations.RunSQL(INSTALL, REMOVE),
    ]
