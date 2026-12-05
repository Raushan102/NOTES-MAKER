-- Durable, short-lived DOST edit proposals with owner isolation and RLS.
-- Proposed content may contain quiz answer keys, so it belongs in the
-- non-exposed private schema, never in PostgREST's public schema.

CREATE SCHEMA IF NOT EXISTS private;

CREATE TABLE IF NOT EXISTS private.note_dost_edit_proposals (
    id VARCHAR(36) PRIMARY KEY,
    owner_id UUID NOT NULL,
    note_id BIGINT NOT NULL,
    topic_id BIGINT NOT NULL,
    expected_version INTEGER NOT NULL CHECK (expected_version >= 0),
    proposed_content JSONB NOT NULL,
    change_summary VARCHAR(500) NOT NULL,
    confirmation_hash VARCHAR(64) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'confirmed', 'expired', 'stale')),
    resulting_version INTEGER,
    expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT (now() AT TIME ZONE 'utc'),
    confirmed_at TIMESTAMP WITHOUT TIME ZONE,
    CONSTRAINT fk_note_dost_proposal_owner_note
        FOREIGN KEY (note_id, owner_id)
        REFERENCES public.user_notes(id, owner_id) ON DELETE CASCADE,
    CONSTRAINT fk_note_dost_proposal_topic_same_note
        FOREIGN KEY (note_id, topic_id)
        REFERENCES public.note_topics(note_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_note_dost_proposals_owner_note
    ON private.note_dost_edit_proposals(owner_id, note_id, created_at DESC);

ALTER TABLE private.note_dost_edit_proposals ENABLE ROW LEVEL SECURITY;
ALTER TABLE private.note_dost_edit_proposals FORCE ROW LEVEL SECURITY;
GRANT USAGE ON SCHEMA private TO authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE private.note_dost_edit_proposals TO authenticated;

DROP POLICY IF EXISTS note_dost_proposals_owner_select ON private.note_dost_edit_proposals;
CREATE POLICY note_dost_proposals_owner_select
    ON private.note_dost_edit_proposals FOR SELECT TO authenticated
    USING (owner_id = auth.uid());

DROP POLICY IF EXISTS note_dost_proposals_owner_insert ON private.note_dost_edit_proposals;
CREATE POLICY note_dost_proposals_owner_insert
    ON private.note_dost_edit_proposals FOR INSERT TO authenticated
    WITH CHECK (owner_id = auth.uid());

DROP POLICY IF EXISTS note_dost_proposals_owner_update ON private.note_dost_edit_proposals;
CREATE POLICY note_dost_proposals_owner_update
    ON private.note_dost_edit_proposals FOR UPDATE TO authenticated
    USING (owner_id = auth.uid())
    WITH CHECK (owner_id = auth.uid());

INSERT INTO public.note_schema_migrations (version, name)
VALUES (13, 'dost_mcp_confirmed_edit_proposals')
ON CONFLICT (version) DO NOTHING;
