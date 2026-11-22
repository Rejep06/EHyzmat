from django.db import migrations

FORWARD = """
CREATE FUNCTION jobs_immutable_moderation_decision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'job moderation decisions are immutable' USING ERRCODE = '23514';
END;
$$;
CREATE TRIGGER jobs_moderation_decision_immutable
BEFORE UPDATE OR DELETE ON jobs_jobmoderationdecision
FOR EACH ROW EXECUTE FUNCTION jobs_immutable_moderation_decision();

CREATE FUNCTION jobs_immutable_moderation_report() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'job vacancy reports are retained' USING ERRCODE = '23514';
    END IF;
    IF (NEW.id, NEW.vacancy_revision_id, NEW.reporter_id, NEW.category, NEW.reason, NEW.created_at)
        IS DISTINCT FROM
        (OLD.id, OLD.vacancy_revision_id, OLD.reporter_id, OLD.category, OLD.reason, OLD.created_at)
        OR (OLD.status <> 'OPEN' AND NEW.status <> OLD.status) THEN
        RAISE EXCEPTION 'job vacancy report history is immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER jobs_vacancy_report_immutable
BEFORE UPDATE OR DELETE ON jobs_vacancyreport
FOR EACH ROW EXECUTE FUNCTION jobs_immutable_moderation_report();
"""

REVERSE = """
DROP TRIGGER jobs_vacancy_report_immutable ON jobs_vacancyreport;
DROP FUNCTION jobs_immutable_moderation_report();
DROP TRIGGER jobs_moderation_decision_immutable ON jobs_jobmoderationdecision;
DROP FUNCTION jobs_immutable_moderation_decision();
"""


class Migration(migrations.Migration):
    dependencies = [("jobs", "0004_immutable_vacancy_revisions")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
