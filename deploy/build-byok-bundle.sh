#!/bin/bash
# Non-executable deployment data: reviewed application files and migrations only.
set -euo pipefail
export LC_ALL=C
cd "$(dirname "$0")/.."
tar --format=ustar --sort=name --mtime='2020-01-01 UTC' --owner=0 --group=0 --numeric-owner --mode=0644 -cf /tmp/byok-release.tar \
  app.py accounts.py ai_multi.py jobs.py providers.py requirements.txt 002_video_jobs.sql 003_ai_providers.sql 004_byok.sql
sha256sum /tmp/byok-release.tar
