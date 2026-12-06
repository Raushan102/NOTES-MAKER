-- Enforce same-note relationships across the structured note hierarchy.
-- Run after 002_structured_user_notes.sql. This migration does not delete data.
--
-- The composite foreign keys prevent a valid ID from another note being
-- attached to this note's unit, topic, syllabus version or reading progress.

ALTER TABLE public.user_notes
    ADD CONSTRAINT uq_user_notes_id_owner UNIQUE (id, owner_id);

ALTER TABLE public.note_syllabus_versions
    ADD CONSTRAINT uq_note_syllabus_note_id UNIQUE (note_id, id);

ALTER TABLE public.note_units
    ADD CONSTRAINT uq_note_units_note_id UNIQUE (note_id, id),
    ADD CONSTRAINT uq_note_units_version_identity UNIQUE (note_id, id, syllabus_version_id),
    ADD CONSTRAINT fk_note_units_version_same_note
        FOREIGN KEY (note_id, syllabus_version_id)
        REFERENCES public.note_syllabus_versions (note_id, id)
        ON DELETE CASCADE;

ALTER TABLE public.note_topics
    ADD CONSTRAINT uq_note_topics_note_id UNIQUE (note_id, id),
    ADD CONSTRAINT ck_note_topics_generation_status
        CHECK (generation_status IN ('pending', 'queued', 'generating', 'completed', 'failed', 'needs_update', 'archived'));

ALTER TABLE public.note_topic_placements
    ADD CONSTRAINT uq_note_topic_placements_identity
        UNIQUE (id, note_id, syllabus_version_id, unit_id),
    ADD CONSTRAINT fk_note_placements_version_same_note
        FOREIGN KEY (note_id, syllabus_version_id)
        REFERENCES public.note_syllabus_versions (note_id, id)
        ON DELETE CASCADE,
    ADD CONSTRAINT fk_note_placements_unit_same_version
        FOREIGN KEY (note_id, unit_id, syllabus_version_id)
        REFERENCES public.note_units (note_id, id, syllabus_version_id)
        ON DELETE CASCADE,
    ADD CONSTRAINT fk_note_placements_topic_same_note
        FOREIGN KEY (note_id, topic_id)
        REFERENCES public.note_topics (note_id, id)
        ON DELETE CASCADE,
    ADD CONSTRAINT fk_note_placements_parent_same_version
        FOREIGN KEY (parent_placement_id, note_id, syllabus_version_id, unit_id)
        REFERENCES public.note_topic_placements (id, note_id, syllabus_version_id, unit_id)
        ON DELETE CASCADE;

ALTER TABLE public.note_topic_content_versions
    ADD CONSTRAINT fk_note_content_topic_same_note
        FOREIGN KEY (note_id, topic_id)
        REFERENCES public.note_topics (note_id, id)
        ON DELETE CASCADE;

ALTER TABLE public.note_reading_progress
    ADD CONSTRAINT fk_note_progress_owner_same_note
        FOREIGN KEY (note_id, owner_id)
        REFERENCES public.user_notes (id, owner_id)
        ON DELETE CASCADE,
    ADD CONSTRAINT fk_note_progress_topic_same_note
        FOREIGN KEY (note_id, topic_id)
        REFERENCES public.note_topics (note_id, id)
        ON DELETE CASCADE,
    ADD CONSTRAINT ck_note_reading_progress_percentage
        CHECK (percentage >= 0 AND percentage <= 100),
    ADD CONSTRAINT ck_note_reading_progress_status
        CHECK (status IN ('not_started', 'in_progress', 'completed'));

ALTER TABLE public.note_reading_events
    ADD CONSTRAINT fk_note_events_owner_same_note
        FOREIGN KEY (note_id, owner_id)
        REFERENCES public.user_notes (id, owner_id)
        ON DELETE CASCADE,
    ADD CONSTRAINT fk_note_events_topic_same_note
        FOREIGN KEY (note_id, topic_id)
        REFERENCES public.note_topics (note_id, id)
        ON DELETE CASCADE,
    ADD CONSTRAINT ck_note_reading_events_percentage
        CHECK (percentage >= 0 AND percentage <= 100);

-- RLS remains the user-facing access boundary. Composite foreign keys above
-- are an additional integrity boundary, not a replacement for RLS.

-- Record the completed migration level. The backend checks this marker before
-- serving requests, so partially migrated PostgreSQL databases fail closed.
CREATE TABLE IF NOT EXISTS public.note_schema_migrations (
    version INTEGER PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    applied_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);

INSERT INTO public.note_schema_migrations (version, name)
VALUES
    (1, 'user_notes_rls'),
    (2, 'structured_user_notes'),
    (3, 'note_relationship_integrity')
ON CONFLICT (version) DO NOTHING;
