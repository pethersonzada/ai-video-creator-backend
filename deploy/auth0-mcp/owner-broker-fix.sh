#!/bin/bash
# Update only the fixed broker and its tests. Socket-activated broker reads code per connection.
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
files=(broker.py test_admin.py)
old=(d860a4acf44047ac6e93e688e2e5ba292eeb05e8 ce69afba8904491c6505708df4a04cee0e127fa1)
for i in "${!files[@]}";do
 f=${files[$i]}
 [[ -f "$dest/$f" && ! -L "$dest/$f" && $(git hash-object "$dest/$f") == "${old[$i]}" ]]
done
backup=$(mktemp -d /var/backups/avc-auth0-mcp/broker-fix.XXXXXX)
for f in "${files[@]}";do cp -a "$dest/$f" "$backup/";done
changed=0
cleanup(){
 rc=$?
 if ((changed));then
  for f in "${files[@]}";do
   staged=$(mktemp "$dest/.broker-rollback.XXXXXX")
   install -m 0644 "$backup/$f" "$staged"
   mv -T "$staged" "$dest/$f"
  done
  echo "Broker files restored"
 fi
 exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
changed=1
for f in "${files[@]}";do
 staged=$(mktemp "$dest/.broker-update.XXXXXX")
 install -m 0644 "$src/$f" "$staged"
 mv -T "$staged" "$dest/$f"
done
cd "$dest"
runuser -u avc-auth0-mcp -- "$dest/venv/bin/python" -B "$dest/test_admin.py"
# Owner-side fixed read-only smoke tests. No network auth bypass or new endpoint.
env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin AVC_AUTH0_CLIENT_ID=fixture_client_id_123456789 AVC_AUTH0_OWNER_SUB='auth0|fixture_owner_12345678' "$dest/venv/bin/python" -B - <<'PY'
import broker
for operation in ("queue_status","generation_status","audit_status"):
    result=broker.read(operation)
    assert isinstance(result,dict)
    print("PASS:",operation)
PY
systemctl is-active --quiet avc-auth0-mcp
systemctl is-active --quiet avc-admin-broker.socket
curl -fsS --max-time 5 https://137-131-243-114.sslip.io/ready >/dev/null
changed=0
echo "PASS: broker correction; backup $backup; no backend or MCP restart."
