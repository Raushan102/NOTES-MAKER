-- Persist private quiz submissions and server-graded results.
-- Apply after migrations 001-005. Safe to run more than once.

CREATE TABLE IF NOT EXISTS public.note_quiz_attempts (
    id BIGSERIAL PRIMARY KEY,
    owner_id UUID NOT NULL,
    note_id BIGINT NOT NULL,
    topic_id BIGINT NOT NULL,
    content_version INTEGER NOT NULL CHECK (content_version >= 1),
    idempotency_key VARCHAR(36),
    answers JSONB NOT NULL,
    score INTEGER NOT NULL CHECK (score >= 0),
    total_questions INTEGER NOT NULL CHECK (total_questions > 0),
    results JSONB NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc'),
    CONSTRAINT uq_note_quiz_attempt_idempotency UNIQUE (owner_id, idempotency_key),
    CONSTRAINT ck_note_quiz_attempt_score CHECK (score <= total_questions),
    CONSTRAINT fk_note_quiz_attempt_owner_note
        FOREIGN KEY (note_id, owner_id)
        REFERENCES public.user_notes(id, owner_id) ON DELETE CASCADE,
    CONSTRAINT fk_note_quiz_attempt_topic_same_note
        FOREIGN KEY (note_id, topic_id)
        REFERENCES public.note_topics(note_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_note_quiz_attempts_owner_topic
    ON public.note_quiz_attempts(owner_id, note_id, topic_id, created_at DESC);

ALTER TABLE public.note_quiz_attempts ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_quiz_attempts'
          AND policyname = 'note_quiz_attempts_owner_select'
    ) THEN
        CREATE POLICY note_quiz_attempts_owner_select
            ON public.note_quiz_attempts FOR SELECT TO authenticated
            USING (owner_id = auth.uid());
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_quiz_attempts'
          AND policyname = 'note_quiz_attempts_owner_insert'
    ) THEN
        CREATE POLICY note_quiz_attempts_owner_insert
            ON public.note_quiz_attempts FOR INSERT TO authenticated
            WITH CHECK (owner_id = auth.uid());
    END IF;
END
$$;

GRANT SELECT, INSERT ON public.note_quiz_attempts TO authenticated;
GRANT USAGE, SELECT ON SEQUENCE public.note_quiz_attempts_id_seq TO authenticated;

CREATE TABLE IF NOT EXISTS public.note_schema_migrations (
    version INTEGER PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    applied_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);

INSERT INTO public.note_schema_migrations (version, name)
VALUES (6, 'private_note_quiz_attempts_and_grading')
ON CONFLICT (version) DO NOTHING;
