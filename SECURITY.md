# Security policy

This repository is source-available under the proprietary LICENSE. Public visibility is not authorization to use the hosted service, obtain user data, execute remote tasks, or distribute derivatives. Third-party materials retain their own licenses.

Report suspected vulnerabilities privately to the repository owner using GitHub's private vulnerability reporting when enabled. Do not publish live credentials, personal data, operational logs, exploit payloads or private recordings in issues. Use synthetic fixtures for reproduction.

Public CI must use GitHub-hosted runners, least-privilege read-only tokens and pinned Actions. It must not receive production credentials or deploy on pull requests. Administrative operations require explicit owner authorization, protected environments, and the applicable server-side checks. The permanent Android signing key remains outside GitHub. No production changes are authorized by a successful CI run alone.

The owner must configure GitHub environment and branch protections; this policy and CODEOWNERS alone do not enforce them.
