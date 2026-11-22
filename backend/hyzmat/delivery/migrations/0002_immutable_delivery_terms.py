from django.db import migrations

FORWARD = """
CREATE FUNCTION delivery_agreement_immutable_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Delivery agreements are retained' USING ERRCODE = '23514';
    END IF;
    IF (to_jsonb(NEW) - ARRAY['rejected_at', 'rejected_by_id'])
       IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['rejected_at', 'rejected_by_id']) THEN
        RAISE EXCEPTION 'Delivery agreement terms are immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.rejected_at IS NOT NULL
       AND (NEW.rejected_at, NEW.rejected_by_id)
           IS DISTINCT FROM (OLD.rejected_at, OLD.rejected_by_id) THEN
        RAISE EXCEPTION 'Delivery agreement rejection is immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.rejected_at IS NULL AND NEW.rejected_at IS NOT NULL AND (
        NEW.rejected_by_id = NEW.proposed_by_id
        OR NEW.rejected_at < OLD.created_at
        OR (SELECT count(*) FROM delivery_deliveryagreementacceptance
            WHERE agreement_id = NEW.id) >= 2
        OR NOT EXISTS (
            SELECT 1 FROM orders_order placed
            WHERE placed.id = OLD.order_id AND (
                placed.client_id = NEW.rejected_by_id OR EXISTS (
                    SELECT 1 FROM orders_orderassignment assignment
                    WHERE assignment.order_id = placed.id AND assignment.released_at IS NULL
                        AND assignment.executor_id = NEW.rejected_by_id
                )
            )
        )
    ) THEN
        RAISE EXCEPTION 'Delivery agreement cannot be rejected' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER delivery_agreement_immutable
    BEFORE UPDATE OR DELETE ON delivery_deliveryagreement
    FOR EACH ROW EXECUTE FUNCTION delivery_agreement_immutable_guard();

CREATE FUNCTION delivery_acceptance_immutable_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    rejected_at_value timestamptz;
    order_value orders_order.id%TYPE;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Delivery agreement acceptance is immutable' USING ERRCODE = '23514';
    END IF;
    SELECT rejected_at, order_id INTO rejected_at_value, order_value
    FROM delivery_deliveryagreement WHERE id = NEW.agreement_id FOR UPDATE;
    IF rejected_at_value IS NOT NULL OR NOT EXISTS (
        SELECT 1 FROM orders_order placed
        WHERE placed.id = order_value AND (
            (NEW.side = 'CLIENT' AND NEW.actor_id = placed.client_id)
            OR (NEW.side = 'EXECUTOR' AND NEW.actor_id <> placed.client_id AND EXISTS (
                SELECT 1 FROM orders_orderassignment assignment
                WHERE assignment.order_id = placed.id AND assignment.released_at IS NULL
                    AND assignment.executor_id = NEW.actor_id
            ))
        )
    ) THEN
        RAISE EXCEPTION 'Delivery agreement acceptance is invalid' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER delivery_acceptance_immutable
    BEFORE INSERT OR UPDATE OR DELETE ON delivery_deliveryagreementacceptance
    FOR EACH ROW EXECUTE FUNCTION delivery_acceptance_immutable_guard();

CREATE FUNCTION delivery_evidence_immutable_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Delivery operational evidence is immutable' USING ERRCODE = '23514';
END;
$$;
CREATE TRIGGER delivery_contact_attempt_immutable
    BEFORE UPDATE OR DELETE ON delivery_deliverycontactattempt
    FOR EACH ROW EXECUTE FUNCTION delivery_evidence_immutable_guard();
CREATE TRIGGER delivery_incident_immutable
    BEFORE UPDATE OR DELETE ON delivery_deliveryincident
    FOR EACH ROW EXECUTE FUNCTION delivery_evidence_immutable_guard();
"""

REVERSE = """
DROP TRIGGER delivery_incident_immutable ON delivery_deliveryincident;
DROP TRIGGER delivery_contact_attempt_immutable ON delivery_deliverycontactattempt;
DROP FUNCTION delivery_evidence_immutable_guard();
DROP TRIGGER delivery_acceptance_immutable ON delivery_deliveryagreementacceptance;
DROP FUNCTION delivery_acceptance_immutable_guard();
DROP TRIGGER delivery_agreement_immutable ON delivery_deliveryagreement;
DROP FUNCTION delivery_agreement_immutable_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("delivery", "0001_initial")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
