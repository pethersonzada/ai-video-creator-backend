# Complement V2: acceptance boundary

This candidate provisions fourteen reviewed roles, not unrestricted infrastructure access.
The five added roles have closed parameters:

* worker_release / worker_revert: exact reviewed revision and manifest SHA256; switch a stopped worker's single durable selection record. Pre-staged root-owned complete runtime and assets required; no git, pip or npm executed by root.
* migration: fixed 008_task_recovery only, advisory lock, encrypted backup, transaction and checksum ledger. No arbitrary SQL.
* project_apply / project_restore: exact before/after SHA256 of the single JSON render-policy file, limited to known profiles, backup by digest; no arbitrary executable or credential file editing.
* package_upgrade: exact SHA256 of a locally reviewed package version map; no additional package names or repositories from MCP, refuse unpinned dependency additions and existing package upgrades.
* publish_android: approved version and hash, existing key and secret required, separate non-login signer and verifier UIDs, no APK parsers executing as root, root:ai-video 0640 publication. Verify key fingerprint and output certificate with the expected public SHA256. Endpoint remains opt-in and must be included in a separately reviewed backend deployment.

A staging/configuration contract is not equivalent to provisioned assets. In particular the known 956 MiB Oracle host cannot be assumed to run the Atelier/Kokoro stack inside a 512 MiB cap. No engine/runtime/assets or exact package versions are invented in this candidate. The service does not start automatically, and production generation or APK signing cannot be claimed until the corresponding preconditions and real host tests pass. A root-owned input/manifest and owner approval are required independently for each operation. The existing Auth0 scopes are unchanged.

Installation rollback covers MCP files, new role assets and the worker unit/launcher. Newly created no-login identities and empty/data directories remain after rollback, rather than deleting data. The durable PREPARED marker distinguishes incomplete copy from a transaction eligible for rollback. --recover requires operator interaction; no automatic post-reboot recovery is claimed. Boot-bound one-use tickets reject replay; interrupted dispatch may require a new approval. Independent validation of privilege, real filesystem user/group and signing fingerprint remains mandatory. Do not install a candidate on the strength of CI alone.
