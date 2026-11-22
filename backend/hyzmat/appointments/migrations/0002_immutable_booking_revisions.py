from django.db import migrations

FORWARD = """
CREATE FUNCTION appointment_booking_revision_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Appointment booking revisions are retained' USING ERRCODE = '23514';
    END IF;
    IF (to_jsonb(NEW) - 'superseded_at') IS DISTINCT FROM
       (to_jsonb(OLD) - 'superseded_at')
       OR OLD.superseded_at IS NOT NULL OR NEW.superseded_at IS NULL THEN
        RAISE EXCEPTION 'Appointment booking revision is immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER appointment_booking_revision_immutable
    BEFORE UPDATE OR DELETE ON appointments_bookingrevision
    FOR EACH ROW EXECUTE FUNCTION appointment_booking_revision_immutable();
"""

REVERSE = """
DROP TRIGGER appointment_booking_revision_immutable ON appointments_bookingrevision;
DROP FUNCTION appointment_booking_revision_immutable();
"""


class Migration(migrations.Migration):
    dependencies = [("appointments", "0001_initial")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
