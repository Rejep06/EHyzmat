from django.db import migrations

FORWARD = """
CREATE FUNCTION delivery_policy_version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Delivery policy versions are retained' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF jsonb_typeof(NEW.allowed_content_codes) IS DISTINCT FROM 'array'
           OR jsonb_typeof(NEW.prohibited_content_codes) IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION 'Delivery content codes must be arrays' USING ERRCODE = '23514';
        END IF;
        IF jsonb_array_length(NEW.allowed_content_codes) NOT BETWEEN 1 AND 100
           OR jsonb_array_length(NEW.prohibited_content_codes) > 100
           OR btrim(NEW.legal_reference) = ''
           OR NOT EXISTS (
                SELECT 1 FROM catalog_category WHERE id = NEW.category_id AND workflow = 'DELIVERY'
           ) THEN
            RAISE EXCEPTION 'Delivery policy is invalid' USING ERRCODE = '23514';
        END IF;
        IF EXISTS (
            SELECT 1
            FROM jsonb_array_elements(NEW.allowed_content_codes || NEW.prohibited_content_codes)
                AS entry(code)
            GROUP BY code
            HAVING count(*) > 1 OR jsonb_typeof(code) <> 'string'
                OR (code #>> '{}') !~ '^[A-Za-z0-9_-]{1,64}$'
        ) THEN
            RAISE EXCEPTION 'Delivery content codes must be unique slugs' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF (to_jsonb(NEW) - ARRAY[
            'approved_by_id', 'approved_at', 'approval_key', 'approval_reason',
            'approval_category_version', 'retired_at'
        ]) IS DISTINCT FROM (to_jsonb(OLD) - ARRAY[
            'approved_by_id', 'approved_at', 'approval_key', 'approval_reason',
            'approval_category_version', 'retired_at'
        ]) THEN
        RAISE EXCEPTION 'Delivery policy terms are immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.approved_at IS NOT NULL AND (
        NEW.approved_by_id, NEW.approved_at, NEW.approval_key, NEW.approval_reason,
        NEW.approval_category_version
    ) IS DISTINCT FROM (
        OLD.approved_by_id, OLD.approved_at, OLD.approval_key, OLD.approval_reason,
        OLD.approval_category_version
    ) THEN
        RAISE EXCEPTION 'Delivery policy approval is immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.retired_at IS NOT NULL AND NEW.retired_at IS DISTINCT FROM OLD.retired_at THEN
        RAISE EXCEPTION 'Delivery policy retirement is immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER delivery_policy_version_immutable
    BEFORE INSERT OR UPDATE OR DELETE ON delivery_deliverypolicy
    FOR EACH ROW EXECUTE FUNCTION delivery_policy_version_guard();
"""

REVERSE = """
DROP TRIGGER delivery_policy_version_immutable ON delivery_deliverypolicy;
DROP FUNCTION delivery_policy_version_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("delivery", "0002_immutable_delivery_terms")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
