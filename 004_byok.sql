BEGIN;
CREATE TABLE IF NOT EXISTS accounts (
 id uuid PRIMARY KEY, username text UNIQUE NOT NULL CHECK(username ~ '^[a-z0-9_.-]{3,40}$'),
 password_hash text NOT NULL, admin boolean NOT NULL DEFAULT false, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS account_sessions (
 token_hash bytea PRIMARY KEY, account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
 expires_at timestamptz NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS account_sessions_account ON account_sessions(account_id);
CREATE TABLE IF NOT EXISTS account_invites (
 token_hash bytea PRIMARY KEY, expires_at timestamptz NOT NULL, created_by uuid NOT NULL REFERENCES accounts(id)
);
CREATE TABLE IF NOT EXISTS auth_attempts (
 username text NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS auth_attempts_time ON auth_attempts(created_at);
CREATE OR REPLACE FUNCTION app_account() RETURNS uuid LANGUAGE sql STABLE AS $$
 SELECT nullif(current_setting('app.account_id',true),'')::uuid
$$;
ALTER TABLE projects ADD COLUMN IF NOT EXISTS account_id uuid REFERENCES accounts(id);
ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS account_id uuid REFERENCES accounts(id);
CREATE INDEX IF NOT EXISTS projects_account ON projects(account_id,id DESC);
CREATE INDEX IF NOT EXISTS jobs_account ON video_jobs(account_id,created_at DESC);
ALTER TABLE projects ENABLE ROW LEVEL SECURITY;
ALTER TABLE projects FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS projects_tenant ON projects;
CREATE POLICY projects_tenant ON projects USING (
 account_id=app_account() OR (account_id IS NULL AND current_setting('app.bootstrap',true)='yes')
) WITH CHECK(account_id=app_account());
ALTER TABLE video_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE video_jobs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS jobs_tenant ON video_jobs;
CREATE POLICY jobs_tenant ON video_jobs USING (
 account_id=app_account() OR (account_id IS NOT NULL AND current_setting('app.worker',true)='yes')
) WITH CHECK(account_id=app_account() OR (account_id IS NOT NULL AND current_setting('app.worker',true)='yes'));
-- Legacy provider rows remain quarantined; never read or silently assign them.
CREATE TABLE IF NOT EXISTS byok_provider_config (
 account_id uuid NOT NULL DEFAULT app_account() REFERENCES accounts(id),
 provider text NOT NULL CHECK(provider IN ('groq','openrouter','cerebras')),
 secret bytea NOT NULL, models jsonb NOT NULL, enabled boolean NOT NULL DEFAULT false,
 free_attested boolean NOT NULL DEFAULT false, trial_until timestamptz,
 rpm integer NOT NULL CHECK(rpm BETWEEN 1 AND 20), rpd integer NOT NULL CHECK(rpd BETWEEN 1 AND 50),
 failures integer NOT NULL DEFAULT 0, blocked_until timestamptz, updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(account_id,provider)
);
CREATE TABLE IF NOT EXISTS byok_calls (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, account_id uuid NOT NULL DEFAULT app_account() REFERENCES accounts(id),
 provider text NOT NULL, model text NOT NULL, stage text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), status text NOT NULL DEFAULT 'started',
 input_tokens integer, output_tokens integer, latency_ms integer
);
CREATE INDEX IF NOT EXISTS byok_calls_window ON byok_calls(account_id,provider,created_at);
CREATE TABLE IF NOT EXISTS byok_cache (
 account_id uuid NOT NULL DEFAULT app_account() REFERENCES accounts(id), cache_key text NOT NULL,
 result jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(account_id,cache_key)
);
CREATE TABLE IF NOT EXISTS byok_ratings (
 account_id uuid NOT NULL DEFAULT app_account() REFERENCES accounts(id),
 job_id uuid NOT NULL REFERENCES video_jobs(id), provider text NOT NULL, model text NOT NULL,
 narrative integer NOT NULL CHECK(narrative BETWEEN 1 AND 5),
 coherence integer NOT NULL CHECK(coherence BETWEEN 1 AND 5),
 creativity integer NOT NULL CHECK(creativity BETWEEN 1 AND 5),
 PRIMARY KEY(account_id,job_id,provider,model)
);
DO $$
DECLARE t text;
BEGIN
 FOREACH t IN ARRAY ARRAY['byok_provider_config','byok_calls','byok_cache','byok_ratings'] LOOP
   EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
   EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',t);
   EXECUTE format('DROP POLICY IF EXISTS tenant ON %I',t);
   EXECUTE format('CREATE POLICY tenant ON %I USING (account_id=app_account()) WITH CHECK (account_id=app_account())',t);
 END LOOP;
END $$;
COMMIT;
