-- Milestone 3.1: Memory Extraction, Provenance & pgvector Hybrid Retrieval

ALTER TABLE memories
    ADD COLUMN IF NOT EXISTS visibility_tier TEXT NOT NULL DEFAULT 'full',
    ADD COLUMN IF NOT EXISTS verification_status TEXT NOT NULL DEFAULT 'candidate',
    ADD COLUMN IF NOT EXISTS confidence DOUBLE PRECISION NOT NULL DEFAULT 0.7,
    ADD COLUMN IF NOT EXISTS occurred_at TIMESTAMPTZ NULL,
    ADD COLUMN IF NOT EXISTS metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ADD COLUMN IF NOT EXISTS search_tsv TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', content)) STORED;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_memories_type') THEN
        ALTER TABLE memories
            ADD CONSTRAINT chk_memories_type
            CHECK (memory_type IN ('semantic', 'episodic', 'conversational'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_memories_visibility') THEN
        ALTER TABLE memories
            ADD CONSTRAINT chk_memories_visibility
            CHECK (visibility_tier IN ('full', 'memory_limited', 'public_only'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_memories_verification') THEN
        ALTER TABLE memories
            ADD CONSTRAINT chk_memories_verification
            CHECK (verification_status IN ('candidate', 'verified', 'rejected'));
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS idx_memories_search_tsv
    ON memories USING GIN (search_tsv);

CREATE INDEX IF NOT EXISTS idx_memories_filter
    ON memories (workspace_id, agent_id, memory_type, visibility_tier, verification_status);

ALTER TABLE memory_sources
    ADD COLUMN IF NOT EXISTS source_start_ms INTEGER NULL,
    ADD COLUMN IF NOT EXISTS source_end_ms INTEGER NULL,
    ADD COLUMN IF NOT EXISTS quote TEXT NULL;

ALTER TABLE memory_embeddings
    ADD COLUMN IF NOT EXISTS embedding_model TEXT NOT NULL DEFAULT 'text-embedding-3-small',
    ADD COLUMN IF NOT EXISTS embedding_version TEXT NOT NULL DEFAULT 'v1';

CREATE UNIQUE INDEX IF NOT EXISTS idx_memory_embeddings_unique
    ON memory_embeddings (memory_id, embedding_model);

CREATE INDEX IF NOT EXISTS idx_memory_embeddings_hnsw
    ON memory_embeddings USING hnsw (embedding vector_cosine_ops);
