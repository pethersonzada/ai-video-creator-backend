# Task recovery v1 — candidate only

Migration 008_task_recovery.sql is additive. Apply and check grants in an isolated restore first. The Oracle deployment is unchanged. Runtime needs SELECT/INSERT on job_events and USAGE/SELECT on its identity sequence; no UPDATE/DELETE on job_events. Forced RLS and account checks are mandatory.

- POST /api/production/jobs and /api/jobs accept optional Idempotency-Key UUID. Scope is account + key; same validated request returns original job, changed request returns 409. Hash excludes server-enriched idea history. Clients persist key before submission; reconcile uncertain HTTP responses.
- GET /api/jobs/{id} returns actual result and attempt. Successful idea/outline/episode/scene operations are persisted checkpoints. Reuse successful outputs; internal model/voice/render checkpoints remain pending.
- POST /api/jobs/{id}/resume requires a new Idempotency-Key UUID. Only interrupted or specifically retryable failed jobs, at most one explicit resume. Same recovery key is idempotent. Completed/cancelled jobs cannot restart. No replay on polling or app closure.
- GET /api/jobs/events?after=0: tenant-scoped events, 100/page, nextCursor. Atomic with job transitions, no prompt/result/secret. WorkManager delivery and retention remain pending.
- Remote execution currently stops at script/direction. No remote voice/render/export claimed; no new billing.
- Single worker remains in API lifespan. Do not start multiple instances. Separate worker needs lease/fencing and Oracle capacity measurement. No deployment from this branch.
