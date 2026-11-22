from django.db import migrations

FORWARD = """
CREATE FUNCTION jobs_guard_resume_head() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.candidate_id IS DISTINCT FROM OLD.candidate_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at
       OR NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'Invalid resume version advance' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER jobs_guard_resume_head
    BEFORE UPDATE ON jobs_candidateresume
    FOR EACH ROW EXECUTE FUNCTION jobs_guard_resume_head();

CREATE FUNCTION jobs_guard_resume_revision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    resume_owner uuid;
    resume_version integer;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Resume revisions are immutable' USING ERRCODE = '23514';
    END IF;

    SELECT candidate_id, version INTO resume_owner, resume_version
    FROM jobs_candidateresume WHERE id = NEW.resume_id;
    IF resume_version IS DISTINCT FROM NEW.version
       OR jsonb_typeof(NEW.skills) IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Invalid resume revision' USING ERRCODE = '23514';
    END IF;

    IF NEW.file_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM jobs_resumefile WHERE id = NEW.file_id AND candidate_id = resume_owner
    ) THEN
        RAISE EXCEPTION 'Resume attachment has a different owner' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER jobs_guard_resume_revision
    BEFORE INSERT OR UPDATE OR DELETE ON jobs_candidateresumeversion
    FOR EACH ROW EXECUTE FUNCTION jobs_guard_resume_revision();

CREATE FUNCTION jobs_guard_resume_file() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Resume attachment metadata is immutable' USING ERRCODE = '23514';
END;
$$;

CREATE TRIGGER jobs_guard_resume_file
    BEFORE UPDATE ON jobs_resumefile
    FOR EACH ROW EXECUTE FUNCTION jobs_guard_resume_file();
"""

REVERSE = """
DROP TRIGGER jobs_guard_resume_file ON jobs_resumefile;
DROP FUNCTION jobs_guard_resume_file();
DROP TRIGGER jobs_guard_resume_revision ON jobs_candidateresumeversion;
DROP FUNCTION jobs_guard_resume_revision();
DROP TRIGGER jobs_guard_resume_head ON jobs_candidateresume;
DROP FUNCTION jobs_guard_resume_head();
"""


class Migration(migrations.Migration):
    dependencies = [("jobs", "0002_immutable_applications")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
