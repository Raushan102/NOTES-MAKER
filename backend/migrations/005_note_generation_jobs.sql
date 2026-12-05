-- Durable, owner-scoped note-topic generation jobs and replayable progress events.
-- Apply after migrations 001-004. This migration is safe to run more than once.

CREATE TABLE IF NOT EXISTS public.note_generation_jobs (
    id BIGSERIAL PRIMARY KEY,
    owner_id UUID NOT NULL,
    note_id BIGINT NOT NULL,
    topic_id BIGINT NOT NULL,
    syllabus_version_id BIGINT NOT NULL,
    expected_content_version INTEGER NOT NULL CHECK (expected_content_version >= 0),
    status VARCHAR(20) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'generating', 'completed', 'failed')),
    stage VARCHAR(80),
    progress INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    error TEXT,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc'),
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc'),
    completed_at TIMESTAMP WITHOUT TIME ZONE,
    CONSTRAINT uq_note_generation_job_identity UNIQUE (id, owner_id, note_id, topic_id),
    CONSTRAINT fk_note_generation_job_owner_note
        FOREIGN KEY (note_id, owner_id)
        REFERENCES public.user_notes(id, owner_id) ON DELETE CASCADE,
    CONSTRAINT fk_note_generation_job_topic_same_note
        FOREIGN KEY (note_id, topic_id)
        REFERENCES public.note_topics(note_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_note_generation_job_syllabus_same_note
        FOREIGN KEY (note_id, syllabus_version_id)
        REFERENCES public.note_syllabus_versions(note_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_note_generation_jobs_owner_note
    ON public.note_generation_jobs(owner_id, note_id, created_at DESC);

CREATE UNIQUE INDEX IF NOT EXISTS uq_note_generation_active_topic
    ON public.note_generation_jobs(note_id, topic_id)
    WHERE status IN ('queued', 'generating');

CREATE TABLE IF NOT EXISTS public.note_generation_events (
    id BIGSERIAL PRIMARY KEY,
    job_id BIGINT NOT NULL,
    owner_id UUID NOT NULL,
    note_id BIGINT NOT NULL,
    topic_id BIGINT NOT NULL,
    event_type VARCHAR(20) NOT NULL
        CHECK (event_type IN ('queued', 'progress', 'completed', 'failed')),
    stage VARCHAR(80) NOT NULL,
    progress INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    message TEXT,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc'),
    CONSTRAINT fk_note_generation_event_job_scope
        FOREIGN KEY (job_id, owner_id, note_id, topic_id)
        REFERENCES public.note_generation_jobs(id, owner_id, note_id, topic_id)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_note_generation_events_job
    ON public.note_generation_events(job_id, id);

ALTER TABLE public.note_generation_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.note_generation_events ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_generation_jobs'
          AND policyname = 'note_generation_jobs_owner_select'
    ) THEN
        CREATE POLICY note_generation_jobs_owner_select
            ON public.note_generation_jobs FOR SELECT TO authenticated
            USING (owner_id = auth.uid());
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_generation_jobs'
          AND policyname = 'note_generation_jobs_owner_insert'
    ) THEN
        CREATE POLICY note_generation_jobs_owner_insert
            ON public.note_generation_jobs FOR INSERT TO authenticated
            WITH CHECK (owner_id = auth.uid());
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_generation_jobs'
          AND policyname = 'note_generation_jobs_owner_update'
    ) THEN
        CREATE POLICY note_generation_jobs_owner_update
            ON public.note_generation_jobs FOR UPDATE TO authenticated
            USING (owner_id = auth.uid())
            WITH CHECK (owner_id = auth.uid());
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_generation_events'
          AND policyname = 'note_generation_events_owner_select'
    ) THEN
        CREATE POLICY note_generation_events_owner_select
            ON public.note_generation_events FOR SELECT TO authenticated
            USING (owner_id = auth.uid());
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_generation_events'
          AND policyname = 'note_generation_events_owner_insert'
    ) THEN
        CREATE POLICY note_generation_events_owner_insert
            ON public.note_generation_events FOR INSERT TO authenticated
            WITH CHECK (owner_id = auth.uid());
    END IF;
END
$$;

GRANT SELECT, INSERT, UPDATE ON public.note_generation_jobs TO authenticated;
GRANT SELECT, INSERT ON public.note_generation_events TO authenticated;
GRANT USAGE, SELECT ON SEQUENCE public.note_generation_jobs_id_seq TO authenticated;
GRANT USAGE, SELECT ON SEQUENCE public.note_generation_events_id_seq TO authenticated;

CREATE TABLE IF NOT EXISTS public.note_schema_migrations (
    version INTEGER PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    applied_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);

INSERT INTO public.note_schema_migrations (version, name)
VALUES (5, 'durable_owner_scoped_note_generation_jobs')
ON CONFLICT (version) DO NOTHING;
