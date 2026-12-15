#!/usr/bin/env bash
# Install only on the existing AVC Oracle host. Does not migrate the TLS proxy.
set -Eeuo pipefail
umask 077
[[ $EUID == 0 && $(hostname) == instance-hunter-amd-84a37a26 ]] || { echo "Host/privilege mismatch";exit 1; }
[[ $# == 1 && ( $1 == --install || $1 == --preflight ) ]] || exit 2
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
# The mandatory Nginx architecture must not silently replace Caddy or compete
# for ports. A Caddy-only host requires a separate owner decision.
if ! systemctl is-active --quiet nginx || systemctl is-active --quiet caddy;then
  echo "BLOCKED_PROXY: Nginx-only HTTPS vhost not confirmed. Existing proxy preserved; no changes."
  exit 3
fi
systemctl is-active --quiet ai-video-creator
systemctl is-active --quiet postgresql
curl -fsS --max-time 8 http://127.0.0.1:8091/ready >/dev/null
curl -fsS --max-time 10 "https://$host/ready" >/dev/null
if [[ -f $conf/installed ]];then
  systemctl is-active --quiet "$service"
  curl -fsS --max-time 10 "https://$host$meta";echo
  [[ $(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' "$resource") == 401 ]]
  echo "Already installed; no changes.";exit 0
fi
site=$(python3 -I "$src/patch_nginx.py" --locate)
echo "Confirmed loaded AVC HTTPS vhost: $site"
if [[ $1 == --preflight ]];then echo "PASS: preflight only; no changes.";exit 0;fi
exec 9>/run/lock/ai-video-ops.lock
flock -n 9 || { echo "AVC maintenance busy";exit 1; }
[[ $(awk '/MemAvailable:/ {print $2}' /proc/meminfo) -ge 180000 ]] || { echo "Low available RAM; no changes";exit 1; }
[[ $(df -Pk /opt | awk 'END {print $4}') -ge 1048576 ]] || { echo "Low disk space; no changes";exit 1; }
if ss -ltnH | awk '{print $4}' | grep -Eq ':8093$';then echo "Port 8093 already occupied";exit 1;fi
for p in "$dest" "$conf" /etc/systemd/system/avc-auth0-mcp.service /var/lib/avc-auth0-mcp /var/backups/avc-auth0-mcp;do
  [[ ! -e $p && ! -L $p ]] || { echo "Existing/partial install: $p; review required";exit 1; }
done
! id "$service" >/dev/null 2>&1
for c in python3 curl runuser nginx systemctl;do command -v "$c" >/dev/null;done
echo "Auth0 identifiers only. Do not enter a password, token or client secret."
read -r -p "AVC-exclusive Auth0 Client ID: " client </dev/tty
read -r -p "Authorized Auth0 user_id (auth0|...): " owner </dev/tty
[[ "$client" =~ ^[A-Za-z0-9_-]{16,128}$ && "$owner" =~ ^auth0\|[A-Za-z0-9_-]{8,128}$ ]] || { echo "Invalid identifiers";exit 2; }
tmp=$(mktemp -d /var/tmp/avc-auth0-setup.XXXXXX)
proxy_changed=0;service_started=0
cleanup(){
  rc=$?
  if ((rc!=0));then
    if ((proxy_changed));then
      if cmp -s "$site" "$tmp/site.after";then
        cp -a /var/backups/avc-auth0-mcp/site.before "$site"
        nginx -t && systemctl reload nginx || echo "Nginx restoration requires review"
      else echo "Proxy configuration changed concurrently; no overwrite";fi
    fi
    if ((service_started));then systemctl disable --now "$service" || true;fi
    echo "Install incomplete. Existing AVC API/DB not modified. Review partial paths before retry."
  fi
  rm -rf -- "$tmp"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
curl -fsS --max-time 12 https://bevans.us.auth0.com/.well-known/openid-configuration -o "$tmp/oidc.json"
python3 - "$tmp/oidc.json" <<'PY'
import json,sys
d=json.load(open(sys.argv[1]))
assert d["issuer"]=="https://bevans.us.auth0.com/"
assert d["jwks_uri"]=="https://bevans.us.auth0.com/.well-known/jwks.json"
assert "S256" in d["code_challenge_methods_supported"]
PY
install -d -m 0700 /var/backups/avc-auth0-mcp
cp -a "$site" /var/backups/avc-auth0-mcp/site.before
printf '%s\n' "$site" > /var/backups/avc-auth0-mcp/site.path
[[ "$(python3 -I "$src/patch_nginx.py" --stage "$tmp/site.after")" == "$site" ]]
useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$service"
install -d -m 0755 "$dest"
install -d -m 0700 "$conf"
for f in server.py policy.py test_policy.py test_server.py requirements.txt patch_nginx.py test_nginx.py;do install -m 0644 "$src/$f" "$dest/$f";done
install -m 0644 "$src/nginx-mcp.conf" "$conf/nginx-mcp.conf"
printf 'AVC_AUTH0_CLIENT_ID=%s\nAVC_AUTH0_OWNER_SUB=%s\n' "$client" "$owner" > "$conf/environment"
chmod 0600 "$conf/environment"
install -d -o "$service" -g "$service" -m 0755 "$dest/venv"
runuser -u "$service" -- python3 -m venv "$dest/venv"
runuser -u "$service" -- "$dest/venv/bin/pip" --isolated install --no-cache-dir --only-binary=:all: -r "$dest/requirements.txt"
chown -R root:root "$dest/venv"
chmod -R go-w "$dest/venv"
runuser -u "$service" -- "$dest/venv/bin/python" -B "$dest/test_policy.py"
runuser -u "$service" -- "$dest/venv/bin/python" -B "$dest/test_server.py"
runuser -u "$service" -- "$dest/venv/bin/python" -B "$dest/test_nginx.py"
install -m 0644 "$src/avc-auth0-mcp.service" /etc/systemd/system/avc-auth0-mcp.service
systemctl daemon-reload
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
nginx -t
systemctl reload nginx
check_public(){
  curl -fsS --max-time 5 -H 'Connection: close' "https://$host$meta" |
    python3 -c 'import json,sys; d=json.load(sys.stdin);assert d["resource"]=="https://137-131-243-114.sslip.io/infra/mcp";assert d["authorization_servers"]==["https://bevans.us.auth0.com/"]' &&
  [[ $(curl -sS --max-time 5 -H 'Connection: close' -o /dev/null -w '%{http_code}' "$resource") == 401 ]] &&
  curl -fsS --max-time 5 -H 'Connection: close' "https://$host/ready" >/dev/null
}
retry check_public
touch "$conf/installed"
echo "PASS: service, isolated tests, local and public OAuth metadata, missing-token 401, original API readiness."
echo "MCP URL: $resource"
echo "Real ChatGPT OAuth and ping/server_status/write_probe still required."
