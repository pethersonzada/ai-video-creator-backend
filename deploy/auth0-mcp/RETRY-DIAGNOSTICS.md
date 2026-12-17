# Candidate: safer retry after incomplete backend deployment

This branch is **not installed** and must not be applied by the unprivileged adapter updater. Independent review of the privileged code remains mandatory.

Observed on Oracle 2026-12-17: deployment 321c083d34b46e2c6fda00ee115e16e36eb12045 failed with CalledProcessError on 2026-12-16. Four installed source hashes remain at the original baseline. The encrypted backup inventory contains an object of 15,306 bytes but restoration was not tested. The exact failing subprocess is not exposed in the existing fixed diagnostics. Do not treat an existing archive as evidence of a complete backup.

The candidate adds fixed phase events for CI provenance, source download, backup preparation/encryption/catalog/cleanup, switch and rollback. No raw stderr, path, arguments or credentials are emitted. It also preserves a prior incomplete recovery journal in a unique directory before a separately approved retry, only after verifying the current BEFORE baseline, file digests and manifest digest. Refuses completed journals, mismatch, unexpected ownership/mode and symlinks. Never deletes the previous archive and always attempts a fresh encrypted backup. No new scopes, arbitrary execution, or production deployment.

The initial V2 installer remains the separately validated immutable commit 146c7333a320379ab1c2c597be665dc0d3a26dc2. This branch does not change that installer, its approved CI, or its pinned payload. This candidate would require a new independent privileged update review.
