-- Owner-scoped multi-topic practice test sessions.
-- Answer keys are read from private.note_topic_quiz_answer_keys only at submit time.
-- Apply after migrations 001-009. Safe to run more than once.

CREATE TABLE IF NOT EXISTS public.note_practice_tests (
    id BIGSERIAL PRIMARY KEY,
    owner_id UUID NOT NULL,
    note_id BIGINT NOT NULL,
    idempotency_key VARCHAR(36),
    topic_ids JSONB NOT NULL,
    questions JSONB NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'submitted')),
    answers JSONB NOT NULL DEFAULT '{}'::jsonb,
    results JSONB NOT NULL DEFAULT '[]'::jsonb,
    performance JSONB NOT NULL DEFAULT '[]'::jsonb,
    score INTEGER NOT NULL DEFAULT 0 CHECK (score >= 0),
    total_questions INTEGER NOT NULL CHECK (total_questions > 0),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc'),
    submitted_at TIMESTAMP WITHOUT TIME ZONE,
    CONSTRAINT uq_note_practice_test_idempotency UNIQUE (owner_id, idempotency_key),
    CONSTRAINT ck_note_practice_test_score CHECK (score <= total_questions),
    CONSTRAINT fk_note_practice_test_owner_note
        FOREIGN KEY (note_id, owner_id)
        REFERENCES public.user_notes(id, owner_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_note_practice_tests_owner_note
    ON public.note_practice_tests(owner_id, note_id, created_at DESC);

ALTER TABLE public.note_practice_tests ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_practice_tests'
          AND policyname = 'note_practice_tests_owner'
    ) THEN
        CREATE POLICY note_practice_tests_owner
            ON public.note_practice_tests FOR ALL TO authenticated
            USING (owner_id = auth.uid())
            WITH CHECK (owner_id = auth.uid());
    END IF;
END
$$;

GRANT SELECT, INSERT, UPDATE ON public.note_practice_tests TO authenticated;
GRANT USAGE, SELECT ON SEQUENCE public.note_practice_tests_id_seq TO authenticated;

CREATE TABLE IF NOT EXISTS public.note_schema_migrations (
    version INTEGER PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    applied_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);

INSERT INTO public.note_schema_migrations (version, name)
VALUES (10, 'note_scoped_multi_topic_practice_tests')
ON CONFLICT (version) DO NOTHING;
