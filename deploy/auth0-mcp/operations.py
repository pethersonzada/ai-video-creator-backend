"""Fixed administrative capability catalog shared by MCP and privileged broker."""
from maintenance_v2 import SCOPES
READ_OPS={
 "release_status":"infra:deploy",
 "queue_status":"infra:database",
 "generation_status":"infra:database",
 "database_status":"infra:database",
 "migration_status":"infra:database",
 "backup_status":"infra:backup",
 "git_status":"infra:files",
 "read_logs":"infra:read",
 "audit_status":"infra:security",
 "package_status":"infra:packages",
 "security_status":"infra:security",
 "docker_status":"infra:system",
 "operation_status":"infra:read",
 "mcp_update_status":"infra:system",
}
READ_OPS.update(SCOPES)
MUTATIONS={
 "restart_service":("infra:services","Restart only ai-video-creator; refuse active queue."),
 "create_backup":("infra:backup","Create a local encrypted PostgreSQL backup; verify catalog, not restore."),
 "deploy_backend":("infra:deploy","Deploy only the root-reviewed manifest pinned to an approved CI run; encrypted backup, source rollback, no automatic generation."),
 "rollback_backend":("infra:deploy","Restore only the exact reviewed source backup; preserve database and jobs."),
}
UNITS={
 "restart_service":"avc-admin-restart.service",
 "create_backup":"avc-admin-backup.service",
 "deploy_backend":"avc-admin-deploy.service",
 "rollback_backend":"avc-admin-rollback.service",
}
