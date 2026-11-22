from django.db import migrations

FORWARD = """
CREATE FUNCTION jobs_vacancy_revision_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Job vacancy revisions are immutable' USING ERRCODE = '23514';
END;
$$;
CREATE TRIGGER jobs_vacancy_revision_immutable
    BEFORE UPDATE OR DELETE ON jobs_vacancyrevision
    FOR EACH ROW EXECUTE FUNCTION jobs_vacancy_revision_immutable();
"""

REVERSE = """
DROP TRIGGER jobs_vacancy_revision_immutable ON jobs_vacancyrevision;
DROP FUNCTION jobs_vacancy_revision_immutable();
"""


class Migration(migrations.Migration):
    dependencies = [("jobs", "0003_immutable_resumes")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
