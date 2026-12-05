-- Note-scoped performance and separately versioned remedial learning content.
-- Apply after migrations 001-006. Safe to run more than once.

CREATE TABLE IF NOT EXISTS public.note_topic_performance (
    id BIGSERIAL PRIMARY KEY,
    owner_id UUID NOT NULL,
    note_id BIGINT NOT NULL,
    topic_id BIGINT NOT NULL,
    content_version INTEGER NOT NULL CHECK (content_version >= 1),
    answers INTEGER NOT NULL DEFAULT 0 CHECK (answers >= 0),
    score DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK (score BETWEEN 0 AND 1),
    is_weak BOOLEAN NOT NULL DEFAULT FALSE,
    is_mastered BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc'),
    CONSTRAINT uq_note_topic_performance_revision
        UNIQUE (owner_id, note_id, topic_id, content_version),
    CONSTRAINT fk_note_topic_performance_owner_note
        FOREIGN KEY (note_id, owner_id)
        REFERENCES public.user_notes(id, owner_id) ON DELETE CASCADE,
    CONSTRAINT fk_note_topic_performance_topic_same_note
        FOREIGN KEY (note_id, topic_id)
        REFERENCES public.note_topics(note_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_note_topic_performance_content_revision
        FOREIGN KEY (topic_id, content_version)
        REFERENCES public.note_topic_content_versions(topic_id, version) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_note_topic_performance_owner_note
    ON public.note_topic_performance(owner_id, note_id);

CREATE TABLE IF NOT EXISTS public.note_topic_remedial_versions (
    id BIGSERIAL PRIMARY KEY,
    owner_id UUID NOT NULL,
    note_id BIGINT NOT NULL,
    topic_id BIGINT NOT NULL,
    source_content_version INTEGER NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 1),
    content JSONB NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc'),
    CONSTRAINT uq_note_topic_remedial_revision
        UNIQUE (topic_id, source_content_version, version),
    CONSTRAINT fk_note_remedial_owner_note
        FOREIGN KEY (note_id, owner_id)
        REFERENCES public.user_notes(id, owner_id) ON DELETE CASCADE,
    CONSTRAINT fk_note_remedial_topic_same_note
        FOREIGN KEY (note_id, topic_id)
        REFERENCES public.note_topics(note_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_note_remedial_source_revision
        FOREIGN KEY (topic_id, source_content_version)
        REFERENCES public.note_topic_content_versions(topic_id, version) ON DELETE CASCADE
);

ALTER TABLE public.note_topic_performance ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.note_topic_remedial_versions ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_topic_performance'
          AND policyname = 'note_topic_performance_owner_select'
    ) THEN
        CREATE POLICY note_topic_performance_owner_select
            ON public.note_topic_performance FOR SELECT TO authenticated
            USING (owner_id = auth.uid());
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_topic_performance'
          AND policyname = 'note_topic_performance_owner_insert'
    ) THEN
        CREATE POLICY note_topic_performance_owner_insert
            ON public.note_topic_performance FOR INSERT TO authenticated
            WITH CHECK (owner_id = auth.uid());
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_topic_performance'
          AND policyname = 'note_topic_performance_owner_update'
    ) THEN
        CREATE POLICY note_topic_performance_owner_update
            ON public.note_topic_performance FOR UPDATE TO authenticated
            USING (owner_id = auth.uid())
            WITH CHECK (owner_id = auth.uid());
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_topic_remedial_versions'
          AND policyname = 'note_topic_remedial_owner_select'
    ) THEN
        CREATE POLICY note_topic_remedial_owner_select
            ON public.note_topic_remedial_versions FOR SELECT TO authenticated
            USING (owner_id = auth.uid());
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_topic_remedial_versions'
          AND policyname = 'note_topic_remedial_owner_insert'
    ) THEN
        CREATE POLICY note_topic_remedial_owner_insert
            ON public.note_topic_remedial_versions FOR INSERT TO authenticated
            WITH CHECK (owner_id = auth.uid());
    END IF;
END
$$;

GRANT SELECT, INSERT, UPDATE ON public.note_topic_performance TO authenticated;
GRANT SELECT, INSERT ON public.note_topic_remedial_versions TO authenticated;
GRANT USAGE, SELECT ON SEQUENCE public.note_topic_performance_id_seq TO authenticated;
GRANT USAGE, SELECT ON SEQUENCE public.note_topic_remedial_versions_id_seq TO authenticated;

CREATE TABLE IF NOT EXISTS public.note_schema_migrations (
    version INTEGER PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    applied_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);

INSERT INTO public.note_schema_migrations (version, name)
VALUES (7, 'note_topic_performance_and_remedial_versions')
ON CONFLICT (version) DO NOTHING;
