# AVC MCP adapter autonomy (candidate)

Scope: preserve the existing 29 operations and 11 OAuth scopes; add three tools for updating/rolling back only `deploy/auth0-mcp/admin_tools.py`, the unprivileged adapter exposed by the MCP service. The root broker, OAuth policy, environment, systemd units, secrets, backend and database are not remotely updateable by this feature.

Approval: exact immutable GitHub commit, before and after SHA-256; bounded fixed-repository download; one-use five-minute confirmation under the existing owner-bound OAuth scope `infra:system`. Deployment is not triggered by GitHub Actions. The adapter is syntax checked (not executed by root), import-checked as the service user, atomically installed, and the MCP restarted. HTTP authorization challenge plus API readiness and file digest are checked; an authenticated live test is still needed after installation. Explicit rollback restores the prior adapter. Failed readiness triggers restoration; a boot-time systemd recovery task handles a retained interrupted transaction. Whole VM loss still requires external emergency access.

New tools: `prepare_adapter_update`, `prepare_adapter_rollback`, `execute_adapter_update`. Existing `mcp_update_status` explains the exact restricted scope. Existing `operation_status` returns a redacted, allowlisted deployment journal failure category when available. No raw journal lines or secrets are returned.

Installer checks exact installed baseline hashes, executes the full fixture suite without privilege, prompts the owner before changing files, holds the existing maintenance locks, preserves selected backend release, backs up server/broker, installs only MCP files/units, and rolls back on failure. Do not rerun the failed backend deployment automatically.

Local fixture verification: 45 tests passed on Python 3.12; Bash parse and payload extraction/fixture execution passed. Actual Oracle Systemd integration and authenticated tool discovery remain to be verified after the owner's bootstrap. The installer runs the suite again in the host's MCP virtual environment.

The adapter runs as the existing service identity: a malicious adapter could misuse accessible service data or credentials. Only approve a reviewed exact revision; this is not a generic shell or a mechanism to alter the root broker. Future privileged capability additions require a separately reviewed bootstrap. The same-host recovery cannot guarantee recovery from complete VM/network failure or a damaged operating system.
