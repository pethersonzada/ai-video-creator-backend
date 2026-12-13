
BEGIN;
CREATE TABLE IF NOT EXISTS ai_provider_config (
 provider text PRIMARY KEY CHECK(provider IN ('groq','openrouter','cerebras')),
 secret bytea NOT NULL, models jsonb NOT NULL, enabled boolean NOT NULL DEFAULT false,
 free_attested boolean NOT NULL DEFAULT false, trial_until timestamptz,
 rpm integer NOT NULL CHECK(rpm BETWEEN 1 AND 20), rpd integer NOT NULL CHECK(rpd BETWEEN 1 AND 50),
 failures integer NOT NULL DEFAULT 0, blocked_until timestamptz,
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ai_calls (
 id bigserial PRIMARY KEY, provider text NOT NULL, model text NOT NULL, stage text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), status text NOT NULL DEFAULT 'started',
 input_tokens integer, output_tokens integer, latency_ms integer
);
CREATE INDEX IF NOT EXISTS ai_calls_window ON ai_calls(provider,created_at);
CREATE TABLE IF NOT EXISTS ai_cache (
 cache_key text PRIMARY KEY, result jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ai_ratings (
 job_id uuid NOT NULL REFERENCES video_jobs(id), provider text NOT NULL, model text NOT NULL,
 narrative integer NOT NULL CHECK(narrative BETWEEN 1 AND 5),
 coherence integer NOT NULL CHECK(coherence BETWEEN 1 AND 5),
 creativity integer NOT NULL CHECK(creativity BETWEEN 1 AND 5),
 PRIMARY KEY(job_id,provider,model)
);
COMMIT;
