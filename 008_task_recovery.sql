BEGIN;
-- Additive; all existing jobs and results are retained.
ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS idempotency_key uuid;
ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS request_fingerprint text;
ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS attempt integer NOT NULL DEFAULT 0;
ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS resume_key uuid;
CREATE UNIQUE INDEX IF NOT EXISTS video_jobs_idempotency_idx
 ON video_jobs(account_id,idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE TABLE IF NOT EXISTS job_events (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 account_id uuid NOT NULL REFERENCES accounts(id),
 job_id uuid NOT NULL REFERENCES video_jobs(id) ON DELETE CASCADE,
 status varchar(24) NOT NULL,
 stage varchar(24) NOT NULL,
 attempt integer NOT NULL,
 error_code varchar(64),
 occurred_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS job_events_account_cursor ON job_events(account_id,id);
ALTER TABLE job_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE job_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS job_events_read ON job_events;
CREATE POLICY job_events_read ON job_events FOR SELECT USING (account_id=app_account());
DROP POLICY IF EXISTS job_events_append ON job_events;
CREATE POLICY job_events_append ON job_events FOR INSERT WITH CHECK (
 account_id IS NOT NULL AND (account_id=app_account() OR current_setting('app.worker',true)='yes')
);
CREATE OR REPLACE FUNCTION emit_video_job_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.account_id IS NULL THEN RETURN NEW; END IF;
 IF TG_OP='UPDATE' THEN
   IF OLD.status IS NOT DISTINCT FROM NEW.status THEN RETURN NEW; END IF;
 END IF;
 -- Serialize cursor allocation per account, not across all tenants.
 PERFORM pg_advisory_xact_lock(hashtextextended(NEW.account_id::text,881));
 INSERT INTO job_events(account_id,job_id,status,stage,attempt,error_code)
 VALUES(NEW.account_id,NEW.id,NEW.status,
  CASE WHEN NEW.request->'production'->>'operation' IN ('idea','outline','episode','scene')
    THEN NEW.request->'production'->>'operation' ELSE 'storyboard' END,
  NEW.attempt,NEW.error_code);
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS video_job_events ON video_jobs;
CREATE TRIGGER video_job_events AFTER INSERT OR UPDATE OF status ON video_jobs
 FOR EACH ROW EXECUTE FUNCTION emit_video_job_event();
COMMIT;
