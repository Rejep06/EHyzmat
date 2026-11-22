from django.db import migrations

FORWARD = """
CREATE FUNCTION payments_immutable_ledger_entry() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Confirmed payment ledger entries are immutable' USING ERRCODE = '23514';
END;
$$;
CREATE TRIGGER payments_transaction_immutable
BEFORE UPDATE OR DELETE ON payments_paymenttransaction
FOR EACH ROW EXECUTE FUNCTION payments_immutable_ledger_entry();
CREATE TRIGGER payments_refund_immutable
BEFORE UPDATE OR DELETE ON payments_paymentrefund
FOR EACH ROW EXECUTE FUNCTION payments_immutable_ledger_entry();

CREATE FUNCTION payments_protect_intent_terms() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Payment intent history cannot be removed' USING ERRCODE = '23514';
    END IF;
    IF (to_jsonb(NEW) - ARRAY['status', 'version'])
        IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['status', 'version']) THEN
        RAISE EXCEPTION 'Payment intent terms are immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER payments_intent_terms_immutable
BEFORE UPDATE OR DELETE ON payments_paymentintent
FOR EACH ROW EXECUTE FUNCTION payments_protect_intent_terms();

CREATE FUNCTION payments_protect_webhook() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Verified payment events cannot be removed' USING ERRCODE = '23514';
    END IF;
    IF (to_jsonb(NEW) - ARRAY['outcome', 'result_code'])
        IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['outcome', 'result_code'])
        OR (OLD.outcome <> 'WAITING_CAPTURE' AND NEW IS DISTINCT FROM OLD) THEN
        RAISE EXCEPTION 'Verified payment event facts are immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER payments_webhook_immutable
BEFORE UPDATE OR DELETE ON payments_paymentwebhookevent
FOR EACH ROW EXECUTE FUNCTION payments_protect_webhook();
"""

REVERSE = """
DROP TRIGGER payments_webhook_immutable ON payments_paymentwebhookevent;
DROP FUNCTION payments_protect_webhook();
DROP TRIGGER payments_intent_terms_immutable ON payments_paymentintent;
DROP FUNCTION payments_protect_intent_terms();
DROP TRIGGER payments_refund_immutable ON payments_paymentrefund;
DROP TRIGGER payments_transaction_immutable ON payments_paymenttransaction;
DROP FUNCTION payments_immutable_ledger_entry();
"""


class Migration(migrations.Migration):
    dependencies = [("payments", "0001_initial")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
