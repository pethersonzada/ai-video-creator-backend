#!/usr/bin/env bash
set -euo pipefail
out="${1:?output directory}"
mkdir -p "$out"
tar --format=ustar --sort=name --mtime='2020-01-01 UTC' --owner=0 --group=0 --numeric-owner --mode=0644 -cf "$out/backend-candidate.tar" app.py accounts.py ai_multi.py jobs.py providers.py cinema_direction.py production.py google_oidc.py render_api.py render_worker.py render_media.py device_render.py requirements.txt 005_production.sql 006_google_oidc.sql 007_account_identity.sql 008_task_recovery.sql deploy/CANDIDATE-RUNBOOK.md
(cd "$out"; sha256sum backend-candidate.tar > SHA256SUMS)
git rev-parse HEAD > "$out/revision.txt"
