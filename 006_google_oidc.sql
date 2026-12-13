
BEGIN;
CREATE TABLE IF NOT EXISTS external_identities (
 provider text NOT NULL CHECK(provider='google'), subject text NOT NULL CHECK(length(subject) BETWEEN 1 AND 255),
 account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
 email text NOT NULL, display_name text NOT NULL DEFAULT '', picture text NOT NULL DEFAULT '',
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(provider,subject), UNIQUE(account_id,provider)
);
CREATE TABLE IF NOT EXISTS oauth_transactions (
 state_hash bytea PRIMARY KEY, browser_hash bytea NOT NULL, nonce text NOT NULL, verifier text NOT NULL,
 mode text NOT NULL CHECK(mode IN ('login','link')),
 account_id uuid REFERENCES accounts(id) ON DELETE CASCADE, session_hash bytea,
 expires_at timestamptz NOT NULL,
 CHECK((mode='login' AND account_id IS NULL AND session_hash IS NULL) OR (mode='link' AND account_id IS NOT NULL AND session_hash IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS oauth_enrollments (
 ticket_hash bytea PRIMARY KEY, browser_hash bytea NOT NULL, subject text NOT NULL,
 email text NOT NULL, display_name text NOT NULL, picture text NOT NULL, expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS oauth_transactions_expiry ON oauth_transactions(expires_at);
CREATE INDEX IF NOT EXISTS oauth_enrollments_expiry ON oauth_enrollments(expires_at);
COMMIT;
