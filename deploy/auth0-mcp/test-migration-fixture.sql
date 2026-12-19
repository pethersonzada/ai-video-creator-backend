CREATE TABLE accounts(id uuid PRIMARY KEY);
CREATE TABLE video_jobs(
 id uuid PRIMARY KEY, account_id uuid NOT NULL REFERENCES accounts(id),
 status varchar(24) NOT NULL, request jsonb NOT NULL DEFAULT '{}', error_code varchar(64)
);
CREATE FUNCTION app_account() RETURNS uuid LANGUAGE sql STABLE AS $$ SELECT NULLIF(current_setting('app.account_id',true),'')::uuid $$;
INSERT INTO accounts VALUES ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa');
INSERT INTO video_jobs(id,account_id,status) VALUES ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb','aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa','queued');
