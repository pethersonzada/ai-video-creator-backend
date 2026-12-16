#!/bin/bash
# Only update the existing AVC MCP discovery adapter; never the application.
set -Eeuo pipefail
umask 077
[[ $EUID == 0 && $(hostname) == instance-hunter-amd-84a37a26 && $# == 0 ]]
src=$(cd "$(dirname "$0")" && pwd)
dest=/opt/avc-auth0-mcp
[[ -f /etc/avc-auth0-mcp/installed && -d "$dest" && ! -L "$dest" ]]
systemctl is-active --quiet avc-auth0-mcp
systemctl is-active --quiet avc-admin-broker.socket
exec 9>/run/lock/ai-video-ops.lock
flock -n 9
files=(admin_tools.py server.py test_server.py)
old=(34491e1ff634e4c84cfe61565a9a93eb02b3ab46 30fc0bb3f23562ada90d7b912d5e8dc2b82b29a0 646786073bf16a330a3e84f265ff4ac80a59c416)
for i in "${!files[@]}";do
 f=${files[$i]}
 [[ -f "$dest/$f" && ! -L "$dest/$f" && $(git hash-object "$dest/$f") == "${old[$i]}" ]]
done
backup=$(mktemp -d /var/backups/avc-auth0-mcp/discovery.XXXXXX)
for f in "${files[@]}";do cp -a "$dest/$f" "$backup/";done
ready(){
 for i in $(seq 1 15);do
  if curl -fsS --max-time 4 https://137-131-243-114.sslip.io/.well-known/oauth-protected-resource/infra/mcp >/dev/null &&
     [[ $(curl -sS --max-time 4 -o /dev/null -w '%{http_code}' https://137-131-243-114.sslip.io/infra/mcp) == 401 ]] &&
     curl -fsS --max-time 4 https://137-131-243-114.sslip.io/ready >/dev/null;then return 0;fi
  sleep 2
 done
 return 1
}
changed=0
cleanup(){
 rc=$?
 if ((changed));then
  for f in "${files[@]}";do cp -a "$backup/$f" "$dest/$f";done
  systemctl restart avc-auth0-mcp || true
  ready || echo "MCP rollback requires review"
 fi
 exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
changed=1
for f in "${files[@]}";do install -m 0644 "$src/$f" "$dest/$f";done
cd "$dest"
for f in test_policy.py test_server.py test_admin.py;do
 runuser -u avc-auth0-mcp -- "$dest/venv/bin/python" -B "$dest/$f"
done
systemctl restart avc-auth0-mcp
ready
changed=0
echo "PASS: MCP discovery patch; backup $backup; original API ready."
