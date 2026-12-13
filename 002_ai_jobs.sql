BEGIN;
CREATE TABLE IF NOT EXISTS ai_jobs (
 id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 theme TEXT NOT NULL,
 mode TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','done','failed','cancelled')),
 stage INTEGER NOT NULL DEFAULT 0,
 result JSONB,
 providers TEXT[] NOT NULL DEFAULT '{}',
 attempts INTEGER NOT NULL DEFAULT 0,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ai_jobs_pending ON ai_jobs (id) WHERE state IN ('queued','running');
CREATE TABLE IF NOT EXISTS ai_usage (
 provider TEXT NOT NULL,
 model TEXT NOT NULL,
 day DATE NOT NULL DEFAULT CURRENT_DATE,
 calls INTEGER NOT NULL DEFAULT 0,
 tokens INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY (provider, model, day)
);
CREATE TABLE IF NOT EXISTS ai_cache (
 key TEXT PRIMARY KEY,
 board JSONB NOT NULL,
 expires_at TIMESTAMPTZ NOT NULL DEFAULT now() + interval '1 day'
);
COMMIT;
