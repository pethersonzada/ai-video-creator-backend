"""Fixed administrative capability catalog shared by MCP and privileged broker."""
READ_OPS={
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
MUTATIONS={
 "restart_service":("infra:services","Restart only ai-video-creator; refuse active queue."),
 "create_backup":("infra:backup","Create a local encrypted PostgreSQL backup; verify catalog, not restore."),
 "deploy_backend":("infra:deploy","Deploy only reviewed strict-storyboard candidate and regenerate once if eligible."),
 "rollback_backend":("infra:deploy","Restore only previous ai_multi.py revision if exact deployed candidate matches; no database rollback."),
}
UNITS={
 "restart_service":"avc-admin-restart.service",
 "create_backup":"avc-admin-backup.service",
 "deploy_backend":"avc-admin-deploy.service",
 "rollback_backend":"avc-admin-rollback.service",
}
