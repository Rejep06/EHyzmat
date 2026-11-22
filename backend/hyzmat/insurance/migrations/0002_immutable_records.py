from django.db import migrations

IMMUTABLE_TABLES = (
    "insurance_insurancepartner",
    "insurance_insuranceproductversion",
    "insurance_policyreference",
    "insurance_ordercoveragesnapshot",
    "insurance_protectionincident",
    "insurance_claimreferral",
    "insurance_claimappeal",
    "insurance_claimappealreferral",
    "insurance_insurerdecision",
    "insurance_externalpayoutreference",
    "insurance_insurancecommand",
)

FORWARD = """
CREATE FUNCTION insurance_immutable_documented_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Insurance provenance is immutable' USING ERRCODE = '23514';
END;
$$;

CREATE FUNCTION insurance_claim_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Insurance claims are retained' USING ERRCODE = '23514';
    END IF;
    IF (to_jsonb(NEW) - 'status' - 'version') IS DISTINCT FROM
       (to_jsonb(OLD) - 'status' - 'version') OR NEW.version <> OLD.version + 1 OR NOT (
        (OLD.status = 'FILED' AND NEW.status = 'REFERRED'
         AND EXISTS (SELECT 1 FROM insurance_claimreferral WHERE claim_id = NEW.id))
        OR (OLD.status = 'REJECTED' AND NEW.status = 'APPEALED'
            AND EXISTS (SELECT 1 FROM insurance_claimappeal WHERE claim_id = NEW.id))
        OR (OLD.status = 'APPEALED' AND NEW.status = 'APPEAL_REFERRED'
            AND EXISTS (
                SELECT 1 FROM insurance_claimappeal a
                JOIN insurance_claimappealreferral r ON r.appeal_id = a.id
                WHERE a.claim_id = NEW.id
            ))
        OR (OLD.status IN ('REFERRED', 'APPEAL_REFERRED')
            AND NEW.status IN ('APPROVED', 'REJECTED')
            AND EXISTS (
                SELECT 1 FROM insurance_insurerdecision d
                WHERE d.claim_id = NEW.id
                AND d.sequence = CASE WHEN OLD.status = 'REFERRED' THEN 1 ELSE 2 END
                AND d.approved = (NEW.status = 'APPROVED')
            ))
        OR (OLD.status = 'APPROVED' AND NEW.status = 'PAID'
            AND EXISTS (SELECT 1 FROM insurance_externalpayoutreference WHERE claim_id = NEW.id))
    ) THEN
        RAISE EXCEPTION 'Insurance status requires documented transition' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER insurance_claim_documented_transition
BEFORE UPDATE OR DELETE ON insurance_protectionclaim
FOR EACH ROW EXECUTE FUNCTION insurance_claim_transition();

CREATE FUNCTION insurance_policy_scope() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM insurance_insuranceproductversion v
        JOIN insurance_insurancepartner p ON p.id = v.partner_id
        WHERE v.id = NEW.product_id AND p.id = NEW.partner_id
        AND (p.synthetic OR (NEW.evidence_id IS NOT NULL AND NEW.confirmed_by_id IS NOT NULL))
        AND v.valid_from <= NEW.issued_at AND NEW.issued_at < v.valid_until
    ) THEN
        RAISE EXCEPTION 'Policy must use documented partner terms' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER insurance_policy_documented_scope
BEFORE INSERT ON insurance_policyreference
FOR EACH ROW EXECUTE FUNCTION insurance_policy_scope();

CREATE FUNCTION insurance_coverage_scope() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM insurance_policyreference pr
        JOIN insurance_insuranceproductversion v ON v.id = pr.product_id
        JOIN insurance_insurancepartner p ON p.id = pr.partner_id
        JOIN orders_order o ON o.id = NEW.order_id
        WHERE pr.id = NEW.policy_id AND o.category_id = v.category_id
        AND o.workflow = NEW.workflow
        AND pr.starts_at <= NEW.risk_starts_at AND NEW.risk_ends_at <= pr.ends_at
        AND (p.synthetic OR (NEW.evidence_id IS NOT NULL AND NEW.confirmed_by_id IS NOT NULL))
    ) THEN
        RAISE EXCEPTION 'Coverage scope is inconsistent' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER insurance_coverage_documented_scope
BEFORE INSERT ON insurance_ordercoveragesnapshot
FOR EACH ROW EXECUTE FUNCTION insurance_coverage_scope();
""" + "\n".join(
    f"CREATE TRIGGER insurance_record_immutable BEFORE UPDATE OR DELETE ON {table} "
    "FOR EACH ROW EXECUTE FUNCTION insurance_immutable_documented_record();"
    for table in IMMUTABLE_TABLES
)

REVERSE = (
    "\n".join(f"DROP TRIGGER insurance_record_immutable ON {table};" for table in IMMUTABLE_TABLES)
    + """
DROP TRIGGER insurance_coverage_documented_scope ON insurance_ordercoveragesnapshot;
DROP FUNCTION insurance_coverage_scope();
DROP TRIGGER insurance_policy_documented_scope ON insurance_policyreference;
DROP FUNCTION insurance_policy_scope();
DROP TRIGGER insurance_claim_documented_transition ON insurance_protectionclaim;
DROP FUNCTION insurance_claim_transition();
DROP FUNCTION insurance_immutable_documented_record();
"""
)


class Migration(migrations.Migration):
    dependencies = [("insurance", "0001_initial")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
