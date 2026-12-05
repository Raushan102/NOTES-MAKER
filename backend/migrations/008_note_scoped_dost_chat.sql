-- Owner- and note-scoped Dost chat history.
-- Apply after migrations 001-007. Safe to run more than once.

CREATE TABLE IF NOT EXISTS public.note_chat_messages (
    id BIGSERIAL PRIMARY KEY,
    owner_id UUID NOT NULL,
    note_id BIGINT NOT NULL,
    topic_id BIGINT NULL,
    role VARCHAR(20) NOT NULL CHECK (role IN ('user', 'assistant')),
    text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 8000),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc'),
    CONSTRAINT fk_note_chat_owner_note
        FOREIGN KEY (note_id, owner_id)
        REFERENCES public.user_notes(id, owner_id) ON DELETE CASCADE,
    CONSTRAINT fk_note_chat_topic_same_note
        FOREIGN KEY (note_id, topic_id)
        REFERENCES public.note_topics(note_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_note_chat_owner_note_created
    ON public.note_chat_messages(owner_id, note_id, created_at DESC, id DESC);

ALTER TABLE public.note_chat_messages ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_chat_messages'
          AND policyname = 'note_chat_owner_select'
    ) THEN
        CREATE POLICY note_chat_owner_select
            ON public.note_chat_messages FOR SELECT TO authenticated
            USING (owner_id = auth.uid());
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'note_chat_messages'
          AND policyname = 'note_chat_owner_insert'
    ) THEN
        CREATE POLICY note_chat_owner_insert
            ON public.note_chat_messages FOR INSERT TO authenticated
            WITH CHECK (owner_id = auth.uid());
    END IF;
END
$$;

GRANT SELECT, INSERT ON public.note_chat_messages TO authenticated;
GRANT USAGE, SELECT ON SEQUENCE public.note_chat_messages_id_seq TO authenticated;

CREATE TABLE IF NOT EXISTS public.note_schema_migrations (
    version INTEGER PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    applied_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);

INSERT INTO public.note_schema_migrations (version, name)
VALUES (8, 'note_scoped_dost_chat')
ON CONFLICT (version) DO NOTHING;
