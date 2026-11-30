-- Milestone 4.1: Voice Profiles & Voice Jobs with paw_app RLS

ALTER TABLE voice_profiles
    ADD COLUMN IF NOT EXISTS display_name TEXT NOT NULL DEFAULT 'Default Voice',
    ADD COLUMN IF NOT EXISTS reference_media_asset_id UUID NULL REFERENCES media_assets(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS reference_text TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS language TEXT NOT NULL DEFAULT 'en',
    ADD COLUMN IF NOT EXISTS provider TEXT NOT NULL DEFAULT 'indicf5',
    ADD COLUMN IF NOT EXISTS sample_rate_hz INTEGER NOT NULL DEFAULT 24000,
    ADD COLUMN IF NOT EXISTS duration_ms INTEGER NULL,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_voice_profiles_provider') THEN
        ALTER TABLE voice_profiles
            ADD CONSTRAINT chk_voice_profiles_provider
            CHECK (provider IN ('indicf5', 'chatterbox', 'chatterbox_turbo', 'indic_parler_tts', 'stub'));
    END IF;
END
$$;

CREATE TABLE IF NOT EXISTS voice_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    agent_id UUID NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    voice_profile_id UUID NOT NULL REFERENCES voice_profiles(id) ON DELETE CASCADE,
    requested_by_user_id UUID NOT NULL REFERENCES users(id),
    job_type TEXT NOT NULL CHECK (job_type IN ('voice.profile_prepare', 'voice.synthesize')),
    provider TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'en',
    input_text TEXT NOT NULL DEFAULT '',
    style_prompt TEXT NULL,
    output_storage_key TEXT NULL,
    duration_ms INTEGER NULL,
    rtf DOUBLE PRECISION NULL,
    ttfa_ms DOUBLE PRECISION NULL,
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'completed', 'failed')),
    error_message TEXT NULL,
    correlation_id TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at TIMESTAMPTZ NULL,
    completed_at TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS idx_voice_jobs_workspace_agent
    ON voice_jobs (workspace_id, agent_id, created_at DESC);

GRANT SELECT, INSERT, UPDATE, DELETE ON voice_jobs TO paw_app;

ALTER TABLE voice_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE voice_jobs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS voice_jobs_isolation_policy ON voice_jobs;
CREATE POLICY voice_jobs_isolation_policy ON voice_jobs
    USING (workspace_id = NULLIF(current_setting('app.current_workspace_id', true), '')::uuid)
    WITH CHECK (workspace_id = NULLIF(current_setting('app.current_workspace_id', true), '')::uuid);
