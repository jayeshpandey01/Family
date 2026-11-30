-- Milestone 4.2: Per-Language Voice Streaming Latency & MOS Metrics

CREATE TABLE IF NOT EXISTS voice_stream_metrics (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    agent_id UUID NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    conversation_id UUID NULL REFERENCES conversations(id) ON DELETE CASCADE,
    turn_id UUID NOT NULL,
    language TEXT NOT NULL DEFAULT 'en',
    provider TEXT NOT NULL DEFAULT 'stub',
    codec TEXT NOT NULL DEFAULT 'pcm',
    tts_first_chunk_ms DOUBLE PRECISION NULL,
    client_ttfa_ms DOUBLE PRECISION NULL,
    tts_rtf DOUBLE PRECISION NULL,
    chunk_interarrival_p95_ms DOUBLE PRECISION NULL,
    underrun_count INTEGER NOT NULL DEFAULT 0,
    mos_indic DOUBLE PRECISION NULL,
    mos_utmos DOUBLE PRECISION NULL,
    dnsmos_ovrl DOUBLE PRECISION NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (workspace_id, turn_id)
);

CREATE INDEX IF NOT EXISTS idx_voice_stream_metrics_ws_lang
    ON voice_stream_metrics (workspace_id, language, created_at DESC);

GRANT SELECT, INSERT, UPDATE, DELETE ON voice_stream_metrics TO paw_app;

ALTER TABLE voice_stream_metrics ENABLE ROW LEVEL SECURITY;
ALTER TABLE voice_stream_metrics FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS voice_stream_metrics_isolation_policy ON voice_stream_metrics;
CREATE POLICY voice_stream_metrics_isolation_policy ON voice_stream_metrics
    USING (workspace_id = NULLIF(current_setting('app.current_workspace_id', true), '')::uuid)
    WITH CHECK (workspace_id = NULLIF(current_setting('app.current_workspace_id', true), '')::uuid);
