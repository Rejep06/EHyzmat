from django.db import migrations

FORWARD = """
CREATE FUNCTION taxi_agreement_immutable_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Taxi agreements are retained' USING ERRCODE = '23514';
    END IF;
    IF (to_jsonb(NEW) - ARRAY['rejected_at', 'rejected_by_id'])
       IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['rejected_at', 'rejected_by_id']) THEN
        RAISE EXCEPTION 'Taxi agreement terms are immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.rejected_at IS NOT NULL
       AND (NEW.rejected_at, NEW.rejected_by_id)
           IS DISTINCT FROM (OLD.rejected_at, OLD.rejected_by_id) THEN
        RAISE EXCEPTION 'Taxi agreement rejection is immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.rejected_at IS NULL AND NEW.rejected_at IS NOT NULL AND (
        NEW.rejected_by_id = NEW.proposed_by_id
        OR (SELECT count(*) FROM taxi_taxiagreementacceptance WHERE agreement_id = NEW.id) >= 2
    ) THEN
        RAISE EXCEPTION 'Taxi agreement cannot be rejected' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER taxi_agreement_immutable
    BEFORE UPDATE OR DELETE ON taxi_taxiagreement
    FOR EACH ROW EXECUTE FUNCTION taxi_agreement_immutable_guard();

CREATE FUNCTION taxi_acceptance_immutable_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    rejected_at_value timestamptz;
    order_value orders_order.id%TYPE;
    client_value orders_order.client_id%TYPE;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Taxi agreement acceptance is immutable' USING ERRCODE = '23514';
    END IF;
    SELECT rejected_at, order_id INTO rejected_at_value, order_value
    FROM taxi_taxiagreement WHERE id = NEW.agreement_id FOR UPDATE;
    SELECT client_id INTO client_value FROM orders_order WHERE id = order_value;
    IF rejected_at_value IS NOT NULL OR (
        (NEW.side = 'CLIENT') IS DISTINCT FROM (NEW.actor_id = client_value)
    ) THEN
        RAISE EXCEPTION 'Taxi agreement acceptance is invalid' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER taxi_acceptance_immutable
    BEFORE INSERT OR UPDATE OR DELETE ON taxi_taxiagreementacceptance
    FOR EACH ROW EXECUTE FUNCTION taxi_acceptance_immutable_guard();

CREATE FUNCTION taxi_offer_immutable_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Taxi offers are retained' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'OPEN' OR NOT EXISTS (
            SELECT 1
            FROM orders_invitation invitation
            JOIN orders_searchround search_round ON search_round.id = invitation.search_round_id
            JOIN taxi_taxiagreement agreement ON agreement.order_id = invitation.order_id
            JOIN executors_executorprofile profile ON profile.user_id = invitation.executor_id
            JOIN taxi_taxiagreementacceptance acceptance ON acceptance.agreement_id = agreement.id
            WHERE invitation.id = NEW.invitation_id AND agreement.id = NEW.agreement_id
                AND agreement.proposed_by_id = invitation.executor_id
                AND agreement.rejected_at IS NULL AND profile.id = NEW.executor_profile_id
                AND acceptance.side = 'EXECUTOR' AND acceptance.actor_id = invitation.executor_id
                AND NEW.expires_at <= LEAST(invitation.expires_at, search_round.expires_at)
        ) THEN
            RAISE EXCEPTION 'Taxi offer terms are invalid' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF (to_jsonb(NEW) - ARRAY['status', 'resolved_at'])
       IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['status', 'resolved_at']) THEN
        RAISE EXCEPTION 'Taxi offer terms are immutable' USING ERRCODE = '23514';
    END IF;
    IF (NEW.status, NEW.resolved_at) IS NOT DISTINCT FROM (OLD.status, OLD.resolved_at) THEN
        RETURN NEW;
    END IF;
    IF OLD.status <> 'OPEN' OR NEW.status NOT IN ('SELECTED', 'CLOSED')
       OR NEW.resolved_at < OLD.created_at THEN
        RAISE EXCEPTION 'Taxi offer resolution is immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.status = 'SELECTED' AND (
        NEW.resolved_at >= OLD.expires_at OR (
            SELECT count(*) FROM taxi_taxiagreementacceptance
            WHERE agreement_id = NEW.agreement_id
        ) <> 2
    ) THEN
        RAISE EXCEPTION 'Taxi offer selection is invalid' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER taxi_offer_immutable
    BEFORE INSERT OR UPDATE OR DELETE ON taxi_offer
    FOR EACH ROW EXECUTE FUNCTION taxi_offer_immutable_guard();
"""

REVERSE = """
DROP TRIGGER taxi_offer_immutable ON taxi_offer;
DROP FUNCTION taxi_offer_immutable_guard();
DROP TRIGGER taxi_acceptance_immutable ON taxi_taxiagreementacceptance;
DROP FUNCTION taxi_acceptance_immutable_guard();
DROP TRIGGER taxi_agreement_immutable ON taxi_taxiagreement;
DROP FUNCTION taxi_agreement_immutable_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("taxi", "0001_initial")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
