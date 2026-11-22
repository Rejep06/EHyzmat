from django.db import migrations

FORWARD = """
CREATE FUNCTION jobs_application_snapshot_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM jobs_vacancyrevision
            WHERE id = NEW.vacancy_revision_id AND vacancy_id = NEW.vacancy_id
        ) OR NOT EXISTS (
            SELECT 1 FROM jobs_candidateresumeversion AS revision
            JOIN jobs_candidateresume AS resume ON resume.id = revision.resume_id
            WHERE revision.id = NEW.resume_version_id AND resume.candidate_id = NEW.candidate_id
        ) THEN
            RAISE EXCEPTION 'Job application snapshots must belong to the vacancy and candidate'
                USING ERRCODE = '23514';
        END IF;
    ELSIF (NEW.id, NEW.vacancy_id, NEW.vacancy_revision_id, NEW.candidate_id,
           NEW.resume_version_id, NEW.cover_letter, NEW.created_at) IS DISTINCT FROM
          (OLD.id, OLD.vacancy_id, OLD.vacancy_revision_id, OLD.candidate_id,
           OLD.resume_version_id, OLD.cover_letter, OLD.created_at) THEN
        RAISE EXCEPTION 'Submitted job application snapshots are immutable'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER jobs_application_snapshot_guard
    BEFORE INSERT OR UPDATE ON jobs_jobapplication
    FOR EACH ROW EXECUTE FUNCTION jobs_application_snapshot_guard();

CREATE FUNCTION jobs_application_history_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Job application status history is append-only' USING ERRCODE = '23514';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM jobs_jobapplication
        WHERE id = NEW.application_id AND version = NEW.version AND status = NEW.status
    ) THEN
        RAISE EXCEPTION 'Job application status event must match the current revision'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER jobs_application_history_guard
    BEFORE INSERT OR UPDATE OR DELETE ON jobs_jobapplicationstatusevent
    FOR EACH ROW EXECUTE FUNCTION jobs_application_history_guard();
"""

REVERSE = """
DROP TRIGGER jobs_application_history_guard ON jobs_jobapplicationstatusevent;
DROP FUNCTION jobs_application_history_guard();
DROP TRIGGER jobs_application_snapshot_guard ON jobs_jobapplication;
DROP FUNCTION jobs_application_snapshot_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("jobs", "0001_initial")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
