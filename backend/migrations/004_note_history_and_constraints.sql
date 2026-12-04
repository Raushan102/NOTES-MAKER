-- Additive hardening for structured notes. Safe to apply after migrations 001-003.
-- Existing content revisions remain valid; their syllabus association is NULL
-- because the original schema did not record that information.

ALTER TABLE public.note_topic_content_versions
    ADD COLUMN IF NOT EXISTS syllabus_version_id BIGINT
        REFERENCES public.note_syllabus_versions(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS ix_note_topic_content_syllabus_version
    ON public.note_topic_content_versions(note_id, syllabus_version_id);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'fk_note_content_syllabus_same_note'
          AND conrelid = 'public.note_topic_content_versions'::regclass
    ) THEN
        ALTER TABLE public.note_topic_content_versions
            ADD CONSTRAINT fk_note_content_syllabus_same_note
            FOREIGN KEY (note_id, syllabus_version_id)
            REFERENCES public.note_syllabus_versions(note_id, id);
    END IF;
END
$$;

-- PostgreSQL treats NULL values as distinct in ordinary unique constraints.
-- These partial indexes enforce unique sibling positions for both roots and
-- nested topics, including rows whose parent_placement_id is NULL.
CREATE UNIQUE INDEX IF NOT EXISTS uq_note_topic_root_position
    ON public.note_topic_placements(syllabus_version_id, unit_id, position)
    WHERE parent_placement_id IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_note_topic_child_position
    ON public.note_topic_placements(syllabus_version_id, unit_id, parent_placement_id, position)
    WHERE parent_placement_id IS NOT NULL;

-- Constrain lifecycle/source values for new and updated rows without blocking
-- rollout if an older database already contains legacy values.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_note_syllabus_source_type') THEN
        ALTER TABLE public.note_syllabus_versions
            ADD CONSTRAINT ck_note_syllabus_source_type
            CHECK (source_type IN ('pasted_text')) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_note_syllabus_parse_status') THEN
        ALTER TABLE public.note_syllabus_versions
            ADD CONSTRAINT ck_note_syllabus_parse_status
            CHECK (parse_status IN ('parsing', 'completed', 'failed')) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_note_content_change_source') THEN
        ALTER TABLE public.note_topic_content_versions
            ADD CONSTRAINT ck_note_content_change_source
            CHECK (change_source IN ('user', 'assistant', 'dost', 'regeneration')) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_note_reading_event_type') THEN
        ALTER TABLE public.note_reading_events
            ADD CONSTRAINT ck_note_reading_event_type
            CHECK (event_type IN ('progress_updated', 'completed')) NOT VALID;
    END IF;
END
$$;

CREATE TABLE IF NOT EXISTS public.note_schema_migrations (
    version INTEGER PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    applied_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);

INSERT INTO public.note_schema_migrations (version, name)
VALUES (4, 'note_content_syllabus_history_and_constraints')
ON CONFLICT (version) DO NOTHING;
