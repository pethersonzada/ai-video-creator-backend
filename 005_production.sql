BEGIN;
CREATE TABLE IF NOT EXISTS production_series (
 id uuid PRIMARY KEY, account_id uuid NOT NULL DEFAULT app_account() REFERENCES accounts(id) ON DELETE CASCADE,
 revision integer NOT NULL DEFAULT 1 CHECK(revision>0), manifest jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS production_series_account ON production_series(account_id,updated_at DESC);
ALTER TABLE production_series ENABLE ROW LEVEL SECURITY;
ALTER TABLE production_series FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS series_tenant ON production_series;
CREATE POLICY series_tenant ON production_series USING(account_id=app_account()) WITH CHECK(account_id=app_account());
CREATE TABLE IF NOT EXISTS production_ideas (
 id uuid PRIMARY KEY, account_id uuid NOT NULL DEFAULT app_account() REFERENCES accounts(id) ON DELETE CASCADE,
 category text NOT NULL, idea jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS production_ideas_account ON production_ideas(account_id,created_at DESC);
ALTER TABLE production_ideas ENABLE ROW LEVEL SECURITY;
ALTER TABLE production_ideas FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ideas_tenant ON production_ideas;
CREATE POLICY ideas_tenant ON production_ideas USING(account_id=app_account()) WITH CHECK(account_id=app_account());
COMMIT;
