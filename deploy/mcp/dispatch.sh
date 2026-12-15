#!/bin/sh
set -eu
case "$SSH_ORIGINAL_COMMAND" in
 ssh_ping|server_status|resource_usage|service_status|read_logs|worker_status|queue_status|backup_status|health_check)
   exec /usr/bin/sudo -n -- /opt/avc-mcp/avc_inspect.py "$SSH_ORIGINAL_COMMAND";;
 *) exit 126;;
esac
