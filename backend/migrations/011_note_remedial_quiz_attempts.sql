-- Private remedial quiz submissions with owner and revision constraints.
-- Apply after migrations 001-010. Safe to run more than once.

CREATE TABLE IF NOT EXISTS public.note_remedial_quiz_attempts (
    id BIGSERIAL PRIMARY KEY,
    owner_id UUID NOT NULL,
    note_id BIGINT NOT NULL,
    topic_id BIGINT NOT NULL,
    source_content_version INTEGER NOT NULL CHECK (source_content_version >= 1),
    remedial_version INTEGER NOT NULL CHECK (remedial_version >= 1),
    idempotency_key VARCHAR(36),
    answers JSONB NOT NULL,
    score INTEGER NOT NULL CHECK (score >= 0 AND score <= total_questions),
    total_questions INTEGER NOT NULL CHECK (total_questions > 0),
    results JSONB NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc'),
    CONSTRAINT uq_note_remedial_attempt_idempotency UNIQUE (owner_id, idempotency_key),
    CONSTRAINT fk_note_remedial_attempt_owner_note
        FOREIGN KEY (note_id, owner_id)
        REFERENCES public.user_notes(id, owner_id) ON DELETE CASCADE,
    CONSTRAINT fk_note_remedial_attempt_topic_same_note
        FOREIGN KEY (note_id, topic_id)
        REFERENCES public.note_topics(note_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_note_remedial_attempt_revision
        FOREIGN KEY (topic_id, source_content_version, remedial_version)
        REFERENCES public.note_topic_remedial_versions(topic_id, source_content_version, version)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_note_remedial_attempt_owner_topic
    ON public.note_remedial_quiz_attempts(owner_id, note_id, topic_id, created_at);

ALTER TABLE public.note_remedial_quiz_attempts ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_remedial_quiz_attempts'
          AND policyname = 'note_remedial_attempt_owner_select'
    ) THEN
        CREATE POLICY note_remedial_attempt_owner_select
            ON public.note_remedial_quiz_attempts FOR SELECT TO authenticated
            USING (owner_id = auth.uid());
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_remedial_quiz_attempts'
          AND policyname = 'note_remedial_attempt_owner_insert'
    ) THEN
        CREATE POLICY note_remedial_attempt_owner_insert
            ON public.note_remedial_quiz_attempts FOR INSERT TO authenticated
            WITH CHECK (owner_id = auth.uid());
    END IF;
END
$$;

GRANT SELECT, INSERT ON public.note_remedial_quiz_attempts TO authenticated;
GRANT USAGE, SELECT ON SEQUENCE public.note_remedial_quiz_attempts_id_seq TO authenticated;

CREATE TABLE IF NOT EXISTS public.note_schema_migrations (
    version INTEGER PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    applied_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);

INSERT INTO public.note_schema_migrations (version, name)
VALUES (11, 'note_remedial_quiz_attempts')
ON CONFLICT (version) DO NOTHING;
