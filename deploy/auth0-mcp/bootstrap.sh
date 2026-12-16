#!/usr/bin/env bash
# Install only on the existing AVC Oracle host. Does not migrate the TLS proxy.
set -Eeuo pipefail
umask 077
[[ $EUID == 0 && $(hostname) == instance-hunter-amd-84a37a26 ]] || { echo "Host/privilege mismatch";exit 1; }
[[ ( $# == 1 && $1 == --preflight ) || ( $# == 3 && ( $1 == --install || $1 == --resume-permissions ) ) ]] || exit 2
resume=0
if [[ $1 == --resume-permissions ]];then resume=1;fi
src=$(cd -- "$(dirname -- "$0")" && pwd)
cd /tmp
dest=/opt/avc-auth0-mcp
conf=/etc/avc-auth0-mcp
service=avc-auth0-mcp
host=137-131-243-114.sslip.io
resource=https://$host/infra/mcp
meta=/.well-known/oauth-protected-resource/infra/mcp
echo "Host: $(hostname)"
for unit in nginx caddy ai-video-creator postgresql docker avc-auth0-mcp;do
  printf '%s: ' "$unit";systemctl is-active "$unit" || true
done
echo "RAM available (KiB): $(awk '/MemAvailable:/ {print $2}' /proc/meminfo)"
echo "Local TCP listeners:"
ss -ltnH | awk '{print $4}' | sort -u
if [[ -f $conf/installed ]];then
  systemctl is-active --quiet "$service"
  systemctl is-active --quiet avc-admin-broker.socket
  if [[ $1 != --preflight ]];then
    grep -Fxq "AVC_AUTH0_CLIENT_ID=$2" "$conf/environment"
    grep -Fxq "AVC_AUTH0_OWNER_SUB=$3" "$conf/environment"
  fi
  curl -fsS --max-time 10 "https://$host$meta";echo
  [[ $(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' "$resource") == 401 ]]
  curl -fsS --max-time 8 "https://$host/ready" >/dev/null
  echo "Already installed; no changes.";exit 0
fi
# Preserve the real HTTPS proxy. Do not install a competing proxy.
ng=0;ca=0
if systemctl is-active --quiet nginx;then ng=1;fi
if systemctl is-active --quiet caddy;then ca=1;fi
[[ $((ng+ca)) == 1 ]] || { echo "BLOCKED_PROXY: ambiguous or unavailable proxy; no changes";exit 3; }
if ((ng));then
 proxy=nginx
 site=$(python3 -I "$src/patch_nginx.py" --locate)
else
 proxy=caddy
 site=/etc/caddy/Caddyfile
 [[ -f "$site" && ! -L "$site" && $(stat -c %u "$site") == 0 ]]
 python3 -I "$src/patch_caddy.py" --check "$site"
fi
echo "Active HTTPS proxy: $proxy; configuration: $site"
systemctl is-active --quiet ai-video-creator
systemctl is-active --quiet postgresql
curl -fsS --max-time 8 http://127.0.0.1:8091/ready >/dev/null
curl -fsS --max-time 10 "https://$host/ready" >/dev/null

if [[ $1 == --preflight ]];then echo "PASS: preflight only; no changes.";exit 0;fi
exec 9>/run/lock/ai-video-ops.lock
flock -n 9 || { echo "AVC maintenance busy";exit 1; }
[[ $(awk '/MemAvailable:/ {print $2}' /proc/meminfo) -ge 180000 ]] || { echo "Low available RAM; no changes";exit 1; }
[[ $(df -Pk /opt | awk 'END {print $4}') -ge 1048576 ]] || { echo "Low disk space; no changes";exit 1; }
if ss -ltnH | awk '{print $4}' | grep -Eq ':8093$';then echo "Port 8093 already occupied";exit 1;fi
for p in /etc/systemd/system/avc-auth0-mcp.service /etc/systemd/system/avc-admin-broker.socket /etc/systemd/system/avc-admin-broker@.service /etc/systemd/system/avc-admin-restart.service /etc/systemd/system/avc-admin-backup.service /etc/systemd/system/avc-admin-deploy.service /etc/systemd/system/avc-admin-rollback.service /run/avc-admin-broker.sock /var/lib/avc-admin-control /var/lib/avc-auth0-mcp;do
  [[ ! -e $p && ! -L $p ]] || { echo "Existing/partial install: $p; review required";exit 1; }
done
if ((resume==0));then
 for p in "$dest" "$conf" /var/backups/avc-auth0-mcp;do
  [[ ! -e "$p" && ! -L "$p" ]] || { echo "Partial install; use reviewed recovery only";exit 1; }
 done
 ! id "$service" >/dev/null 2>&1
fi
for c in python3 curl runuser systemctl git openssl "$proxy";do command -v "$c" >/dev/null;done
# Public configuration identifiers, not a client secret.
client=$2
owner=$3
[[ "$client" =~ ^[A-Za-z0-9_-]{16,128}$ && "$owner" =~ ^auth0\|[A-Za-z0-9_-]{8,128}$ ]] || { echo "Invalid public Auth0 identifiers";exit 2; }
[[ "$(git hash-object "$src/../owner-strict-storyboard.sh")" == 11ffe751e84a4219b48d65126844ce045a70eda2 ]] || { echo "Pinned deploy script mismatch";exit 1; }
systemctl is-active --quiet ai-video-creator
[[ "$(systemctl show -p User --value ai-video-creator)" == ai-video ]]
current=$(readlink -f /opt/ai-video-creator/current)
[[ "$current" == /opt/ai-video-creator/* && -d "$current" ]]
[[ "$(readlink -f "$(systemctl show -p WorkingDirectory --value ai-video-creator)")" == "$current" ]]
echo "Current source path: $current"
echo "Current storyboard source hashes:"
git hash-object "$current/ai_multi.py" "$current/production.py"
echo "Current queue (aggregate, read-only):"
runuser -u postgres -- psql -XAt -v ON_ERROR_STOP=1 -d ai_video -c "SELECT status,count(*) FROM video_jobs GROUP BY status ORDER BY status"
[[ "$(runuser -u postgres -- psql -XAt -v ON_ERROR_STOP=1 -d ai_video -c "SELECT count(*) FROM video_jobs WHERE status IN ('queued','running','cancel_requested')")" == 0 ]] || { echo "Active queue; install refused before changes";exit 1; }
tmp=$(mktemp -d /var/tmp/avc-auth0-setup.XXXXXX)
proxy_changed=0;service_started=0;broker_started=0
validate_proxy(){ if [[ $proxy == nginx ]];then nginx -t;else caddy validate --config "$site" --adapter caddyfile;fi; }
cleanup(){
  rc=$?
  if ((rc!=0));then
    if ((proxy_changed));then
      if cmp -s "$site" "$tmp/site.after";then
        cp -a /var/backups/avc-auth0-mcp/site.before "$site"
        validate_proxy && systemctl reload "$proxy" || echo "Proxy restoration requires review"
      else echo "Proxy configuration changed concurrently; no overwrite";fi
    fi
    if ((service_started));then systemctl disable --now "$service" || true;fi
    if ((broker_started));then systemctl disable --now avc-admin-broker.socket || true;fi
    echo "Install incomplete. Existing AVC API/DB not modified. Review partial paths before retry."
  fi
  rm -rf -- "$tmp"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
curl -fsS --max-time 12 https://petherson-cloud.us.auth0.com/.well-known/openid-configuration -o "$tmp/oidc.json"
python3 - "$tmp/oidc.json" <<'PY'
import json,sys
d=json.load(open(sys.argv[1]))
assert d["issuer"]=="https://petherson-cloud.us.auth0.com/"
assert d["jwks_uri"]=="https://petherson-cloud.us.auth0.com/.well-known/jwks.json"
assert "S256" in d["code_challenge_methods_supported"]
PY
# Record current public routes without disclosing their contents.
snapshot(){
 local tag=$1; local route name code
 for name in stable experimental device;do
  case "$name" in
   stable|experimental) route="/android-updates/$name/manifest.json";;
   device) route="/avc-render/atelier/device.html";;
  esac
  code=$(curl -sS --max-time 8 -H 'Connection: close' -o "$tmp/$tag.$name" -w '%{http_code}' "https://$host$route")
  printf '%s %s %s\n' "$name" "$code" "$(sha256sum "$tmp/$tag.$name" | cut -d' ' -f1)"
 done
}
snapshot before > "$tmp/routes.before"
if ((resume));then
 # Resume only the exact known checkpoint before systemd or proxy changes.
 for p in "$dest" "$dest/venv" "$conf" /var/backups/avc-auth0-mcp;do
  [[ -d "$p" && ! -L "$p" && $(stat -c %u "$p") == 0 ]]
 done
 [[ "$(cat /var/backups/avc-auth0-mcp/site.path)" == "$site" ]]
 [[ "$(cat /var/backups/avc-auth0-mcp/proxy.name)" == "$proxy" ]]
 cmp -s "$site" /var/backups/avc-auth0-mcp/site.before
 [[ "$(getent passwd "$service" | cut -d: -f6,7)" == /nonexistent:/usr/sbin/nologin ]]
 [[ "$(id -gn "$service")" == "$service" && "$(id -Gn "$service")" == "$service" ]]
 [[ "$(stat -c '%a:%u' "$conf/environment")" == 600:0 && ! -L "$conf/environment" ]]
 [[ "$(stat -c '%a:%u' "$conf/backup-passphrase")" == 600:0 && ! -L "$conf/backup-passphrase" ]]
 grep -Fxq "AVC_AUTH0_CLIENT_ID=$client" "$conf/environment"
 grep -Fxq "AVC_AUTH0_OWNER_SUB=$owner" "$conf/environment"
 [[ $(wc -l < "$conf/environment") == 2 ]]
 for f in server.py policy.py admin_tools.py operations.py broker.py test_policy.py test_server.py requirements.txt patch_nginx.py test_nginx.py patch_caddy.py test_admin.py maintenance.sh;do
  [[ -f "$dest/$f" && ! -L "$dest/$f" && $(stat -c %u "$dest/$f") == 0 ]]
  cmp -s "$src/$f" "$dest/$f"
 done
 [[ ! -L "$dest/owner-strict-storyboard.sh" && $(git hash-object "$dest/owner-strict-storyboard.sh") == 11ffe751e84a4219b48d65126844ce045a70eda2 ]]
 cmp -s "$src/nginx-mcp.conf" "$conf/nginx-mcp.conf"
 [[ -z "$(find "$dest/venv" ! -user root -print -quit)" ]]
 echo "PASS: partial checkpoint verified; reuse existing files, dependencies and backup key."
else
 install -d -m 0700 /var/backups/avc-auth0-mcp
 cp -a "$site" /var/backups/avc-auth0-mcp/site.before
 printf '%s\n' "$site" > /var/backups/avc-auth0-mcp/site.path
fi
if [[ $proxy == nginx ]];then
 [[ "$(python3 -I "$src/patch_nginx.py" --stage "$tmp/site.after")" == "$site" ]]
else
 python3 -I "$src/patch_caddy.py" --stage "$site" "$tmp/site.after"
fi
if ((resume==0));then
printf "%s\n" "$proxy" > /var/backups/avc-auth0-mcp/proxy.name
useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$service"
install -d -m 0755 "$dest"
install -d -m 0700 "$conf"
for f in server.py policy.py admin_tools.py operations.py broker.py test_policy.py test_server.py requirements.txt patch_nginx.py test_nginx.py patch_caddy.py test_admin.py;do install -m 0644 "$src/$f" "$dest/$f";done
install -m 0644 "$src/nginx-mcp.conf" "$conf/nginx-mcp.conf"
printf 'AVC_AUTH0_CLIENT_ID=%s\nAVC_AUTH0_OWNER_SUB=%s\n' "$client" "$owner" > "$conf/environment"
chmod 0600 "$conf/environment"
openssl rand -hex 48 > "$conf/backup-passphrase"
chmod 0600 "$conf/backup-passphrase"
install -m 0750 "$src/maintenance.sh" "$dest/maintenance.sh"
install -m 0750 "$src/../owner-strict-storyboard.sh" "$dest/owner-strict-storyboard.sh"
bash -n "$dest/maintenance.sh"
bash -n "$dest/owner-strict-storyboard.sh"
install -d -o "$service" -g "$service" -m 0755 "$dest/venv"
runuser -u "$service" -- python3 -m venv "$dest/venv"
runuser -u "$service" -- "$dest/venv/bin/pip" --isolated install --no-cache-dir --only-binary=:all: -r "$dest/requirements.txt"
chown -R root:root "$dest/venv"
fi
# The installer umask is intentionally 077 for secrets. The isolated venv
# contains only public packages; root-owned executables and directories must
# be readable/traversable by the service user after ownership transfer.
find "$dest/venv" -type d -exec chmod a+rx,go-w {} +
find "$dest/venv" -type f -exec chmod a+rX,go-w {} +
runuser -u "$service" -- "$dest/venv/bin/python" -m pip check
runuser -u "$service" -- "$dest/venv/bin/python" -B "$dest/test_policy.py"
runuser -u "$service" -- "$dest/venv/bin/python" -B "$dest/test_server.py"
runuser -u "$service" -- "$dest/venv/bin/python" -B "$dest/test_nginx.py"
runuser -u "$service" -- "$dest/venv/bin/python" -B "$dest/test_admin.py"
install -m 0644 "$src/avc-auth0-mcp.service" /etc/systemd/system/avc-auth0-mcp.service
for u in avc-admin-broker.socket avc-admin-broker@.service avc-admin-restart.service avc-admin-backup.service avc-admin-deploy.service avc-admin-rollback.service;do install -m 0644 "$src/$u" "/etc/systemd/system/$u";done
systemctl daemon-reload
broker_started=1
systemctl enable --now avc-admin-broker.socket
[[ -S /run/avc-admin-broker.sock ]]
service_started=1
systemctl enable --now "$service"
check_local(){
  curl -fsS --max-time 3 -H 'Connection: close' "http://127.0.0.1:8093$meta" >/dev/null &&
  [[ $(curl -sS --max-time 3 -H 'Connection: close' -o /dev/null -w '%{http_code}' http://127.0.0.1:8093/infra/mcp) == 401 ]]
}
retry(){
  for i in $(seq 1 12);do if "$@";then return 0;fi;sleep 2;done
  return 1
}
retry check_local
cmp -s "$site" /var/backups/avc-auth0-mcp/site.before
staged=$(mktemp --tmpdir="$(dirname "$site")" .avc-mcp.XXXXXX)
cat "$tmp/site.after" > "$staged"
chmod --reference="$site" "$staged"
chown --reference="$site" "$staged"
mv -T "$staged" "$site"
proxy_changed=1
validate_proxy
systemctl reload "$proxy"
check_public(){
  curl -fsS --max-time 5 -H 'Connection: close' "https://$host$meta" |
    python3 -c 'import json,sys; d=json.load(sys.stdin);assert d["resource"]=="https://137-131-243-114.sslip.io/infra/mcp";assert d["authorization_servers"]==["https://petherson-cloud.us.auth0.com/"]' &&
  [[ $(curl -sS --max-time 5 -H 'Connection: close' -o /dev/null -w '%{http_code}' "$resource") == 401 ]] &&
  curl -fsS --max-time 5 -H 'Connection: close' "https://$host/ready" >/dev/null
}
retry check_public
snapshot after > "$tmp/routes.after"
cmp -s "$tmp/routes.before" "$tmp/routes.after" || { echo "Existing APK or renderer route changed; rollback";exit 1; }
cp "$tmp/routes.before" /var/backups/avc-auth0-mcp/routes.before
# Confirm root broker refuses unsigned requests, no privileged action executed.
runuser -u "$service" -- "$dest/venv/bin/python" - <<'PY'
import socket,json
with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
    s.settimeout(15)
    s.connect("/run/avc-admin-broker.sock")
    s.sendall(json.dumps({"token":"invalid","kind":"read","operation":"queue_status"}).encode()+b"\n")
    s.shutdown(socket.SHUT_WR)
    data=b""
    while True:
        block=s.recv(4096)
        if not block:break
        data+=block
        assert len(data)<=65536
    assert json.loads(data)["ok"] is False
print("PASS: root broker rejected invalid bearer")
PY
touch "$conf/installed"
echo "PASS: isolated tests, public OAuth metadata, 401, broker denial, unchanged APK and renderer routes, original API readiness."
echo "MCP URL: $resource"
echo "Real ChatGPT OAuth and ping/server_status/write_probe still required."
