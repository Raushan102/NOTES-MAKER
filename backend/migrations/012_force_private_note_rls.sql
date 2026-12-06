-- Enforce row-level security consistently for every private-note table.
-- Earlier migrations enabled RLS but omitted FORCE on several tables. The
-- authenticated role is now applied at each transaction boundary by the API.
-- Safe to run more than once.

DO $$
DECLARE
    table_name TEXT;
BEGIN
    FOREACH table_name IN ARRAY ARRAY[
        'user_notes',
        'note_syllabus_versions',
        'note_units',
        'note_topics',
        'note_topic_placements',
        'note_topic_content_versions',
        'note_reading_progress',
        'note_reading_events',
        'note_generation_jobs',
        'note_generation_events',
        'note_quiz_attempts',
        'note_topic_performance',
        'note_topic_remedial_versions',
        'note_chat_messages',
        'note_practice_tests',
        'note_remedial_quiz_attempts'
    ]
    LOOP
        IF to_regclass(format('public.%I', table_name)) IS NOT NULL THEN
            EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', table_name);
            EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY', table_name);
        END IF;
    END LOOP;
END
$$;

ALTER TABLE IF EXISTS private.note_topic_quiz_answer_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS private.note_topic_quiz_answer_keys FORCE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS public.note_schema_migrations (
    version INTEGER PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    applied_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);

INSERT INTO public.note_schema_migrations (version, name)
VALUES (12, 'force_row_level_security_for_private_notes')
ON CONFLICT (version) DO NOTHING;
