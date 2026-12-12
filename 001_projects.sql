BEGIN;
CREATE TABLE IF NOT EXISTS projects (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title VARCHAR(160) NOT NULL,
    storyboard JSONB NOT NULL CHECK (jsonb_typeof(storyboard) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
COMMIT;
