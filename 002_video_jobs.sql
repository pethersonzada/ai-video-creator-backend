BEGIN;
CREATE TABLE IF NOT EXISTS video_jobs (
  id UUID PRIMARY KEY,
  provider VARCHAR(40) NOT NULL,
  model VARCHAR(120),
  request JSONB NOT NULL,
  result JSONB,
  status VARCHAR(24) NOT NULL CHECK (status IN ('queued','running','cancel_requested','cancelled','succeeded','failed','interrupted')),
  error_code VARCHAR(64),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS video_jobs_queue_idx ON video_jobs (status,created_at);
CREATE UNIQUE INDEX IF NOT EXISTS video_jobs_one_active_idx ON video_jobs ((1))
  WHERE status IN ('running','cancel_requested');
COMMIT;
