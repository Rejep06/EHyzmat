from django.db import migrations

IMMUTABLE_RECORDS = (
    "revenuecalculation",
    "categoryrevenueallocation",
    "rewardaccrual",
    "settlementstatement",
    "settlementline",
    "reportedservicepayment",
    "rewardscommand",
)

CREATE_RULE_GUARDS = """
CREATE FUNCTION partner_rewards_rule_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    rule_count integer;
    weight_sum integer;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.approved_at IS NOT NULL THEN
            RAISE EXCEPTION 'An allocation rule must start as a draft' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.approved_at IS NOT NULL THEN
        RAISE EXCEPTION 'Approved allocation rules are immutable' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    IF NEW.approved_at IS NOT NULL THEN
        SELECT count(*), coalesce(sum(revenue_weight_bps), 0)
          INTO rule_count, weight_sum
          FROM partner_rewards_categoryallocationweight WHERE rule_id = OLD.id;
        IF rule_count NOT BETWEEN 1 AND 100 OR weight_sum NOT BETWEEN 1 AND 10000 THEN
            RAISE EXCEPTION 'Invalid allocation weights' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER partner_rewards_rule_guard
    BEFORE INSERT OR UPDATE OR DELETE ON partner_rewards_revenueallocationruleversion
    FOR EACH ROW EXECUTE FUNCTION partner_rewards_rule_guard();

CREATE FUNCTION partner_rewards_weight_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    parent_rule uuid;
    parent_approved timestamp with time zone;
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.rule_id IS DISTINCT FROM NEW.rule_id THEN
        RAISE EXCEPTION 'An allocation weight cannot change rule' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'INSERT' THEN
        parent_rule := NEW.rule_id;
    ELSE
        parent_rule := OLD.rule_id;
    END IF;
    SELECT approved_at INTO parent_approved FROM partner_rewards_revenueallocationruleversion
      WHERE id = parent_rule FOR NO KEY UPDATE;
    IF parent_approved IS NOT NULL THEN
        RAISE EXCEPTION 'Approved allocation weights are immutable' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER partner_rewards_weight_guard
    BEFORE INSERT OR UPDATE OR DELETE ON partner_rewards_categoryallocationweight
    FOR EACH ROW EXECUTE FUNCTION partner_rewards_weight_guard();

CREATE FUNCTION partner_rewards_ledger_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Finance ledger records are immutable' USING ERRCODE = '23514';
END;
$$;
"""
DROP_RULE_GUARDS = """
DROP TRIGGER partner_rewards_weight_guard ON partner_rewards_categoryallocationweight;
DROP TRIGGER partner_rewards_rule_guard ON partner_rewards_revenueallocationruleversion;
DROP FUNCTION partner_rewards_weight_guard();
DROP FUNCTION partner_rewards_rule_guard();
DROP FUNCTION partner_rewards_ledger_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("partner_rewards", "0001_initial")]

    operations = [
        migrations.RunSQL(
            sql=CREATE_RULE_GUARDS
            + "\n".join(
                f"CREATE TRIGGER partner_rewards_ledger_guard BEFORE UPDATE OR DELETE "
                f"ON partner_rewards_{name} FOR EACH ROW "
                f"EXECUTE FUNCTION partner_rewards_ledger_guard();"
                for name in IMMUTABLE_RECORDS
            ),
            reverse_sql="\n".join(
                f"DROP TRIGGER partner_rewards_ledger_guard ON partner_rewards_{name};"
                for name in IMMUTABLE_RECORDS
            )
            + DROP_RULE_GUARDS,
        )
    ]
