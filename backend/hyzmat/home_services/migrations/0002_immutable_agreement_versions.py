from django.db import migrations

FORWARD = """
CREATE FUNCTION home_agreement_immutable_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Agreement versions are retained' USING ERRCODE = '23514';
    END IF;
    IF (to_jsonb(NEW) - ARRAY['rejected_at', 'rejected_by_id'])
       IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['rejected_at', 'rejected_by_id']) THEN
        RAISE EXCEPTION 'Agreement terms are immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.rejected_at IS NOT NULL
       AND (NEW.rejected_at, NEW.rejected_by_id)
           IS DISTINCT FROM (OLD.rejected_at, OLD.rejected_by_id) THEN
        RAISE EXCEPTION 'Agreement rejection is immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.rejected_at IS NULL AND NEW.rejected_at IS NOT NULL AND (
        SELECT count(*) FROM home_services_agreementacceptance WHERE agreement_id = NEW.id
    ) >= 2 THEN
        RAISE EXCEPTION 'Accepted agreements cannot be rejected' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER home_agreement_immutable
    BEFORE UPDATE OR DELETE ON home_services_orderagreement
    FOR EACH ROW EXECUTE FUNCTION home_agreement_immutable_guard();

CREATE FUNCTION home_agreement_item_immutable_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Agreement line items are immutable' USING ERRCODE = '23514';
    END IF;
    PERFORM id FROM home_services_orderagreement WHERE id = NEW.agreement_id FOR UPDATE;
    IF EXISTS (SELECT 1 FROM home_services_agreementacceptance
               WHERE agreement_id = NEW.agreement_id) THEN
        RAISE EXCEPTION 'Signed agreement line items are sealed' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER home_agreement_item_immutable
    BEFORE INSERT OR UPDATE OR DELETE ON home_services_agreementlineitem
    FOR EACH ROW EXECUTE FUNCTION home_agreement_item_immutable_guard();

CREATE FUNCTION home_agreement_acceptance_immutable_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    rejected_at_value timestamptz;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Agreement acceptance is immutable' USING ERRCODE = '23514';
    END IF;
    SELECT rejected_at INTO rejected_at_value FROM home_services_orderagreement
    WHERE id = NEW.agreement_id FOR UPDATE;
    IF rejected_at_value IS NOT NULL THEN
        RAISE EXCEPTION 'Rejected agreement cannot be accepted' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER home_agreement_acceptance_immutable
    BEFORE INSERT OR UPDATE OR DELETE ON home_services_agreementacceptance
    FOR EACH ROW EXECUTE FUNCTION home_agreement_acceptance_immutable_guard();
"""

REVERSE = """
DROP TRIGGER home_agreement_acceptance_immutable ON home_services_agreementacceptance;
DROP FUNCTION home_agreement_acceptance_immutable_guard();
DROP TRIGGER home_agreement_item_immutable ON home_services_agreementlineitem;
DROP FUNCTION home_agreement_item_immutable_guard();
DROP TRIGGER home_agreement_immutable ON home_services_orderagreement;
DROP FUNCTION home_agreement_immutable_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("home_services", "0001_initial")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
