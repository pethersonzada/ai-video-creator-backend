#!/usr/bin/env bash
# One-time owner-authorized installation. No modifications to AVC API or database.
set -euo pipefail
umask 077
[[ $EUID == 0 && $(hostname) == instance-hunter-amd-84a37a26 ]] || { echo 'Host/privilege mismatch'; exit 1; }
[[ $# == 2 && $1 =~ ^https://[a-z0-9-]+\.clerk\.accounts\.dev$ && $2 =~ ^user_[A-Za-z0-9]{10,80}$ ]] || { echo 'Usage: bootstrap.sh CLERK_ISSUER OWNER_SUB';exit 2; }
issuer=$1; owner=$2
src=$(cd -- "$(dirname -- "$0")" && pwd)
dest=/opt/avc-mcp
config=/etc/avc-mcp
caddy=/etc/caddy/Caddyfile
marker=$config/installed
exec 9>/run/lock/ai-video-ops.lock
flock -n 9 || { echo 'AVC maintenance lock occupied';exit 1; }
if [[ -f $marker ]]; then
  grep -Fxq "AVC_CLERK_ISSUER=$issuer" "$config/environment"
  grep -Fxq "AVC_OWNER_SUB=$owner" "$config/environment"
  systemctl is-active avc-mcp
  curl -fsS --max-time 10 https://137-131-243-114.sslip.io/.well-known/oauth-protected-resource/mcp
  echo;echo 'Already installed; no files changed';exit 0
fi
for p in "$dest" "$config" /var/lib/avc-mcp-ssh /etc/sudoers.d/avc-mcp /etc/systemd/system/avc-mcp.service /var/backups/avc-mcp; do
  [[ ! -e $p && ! -L $p ]] || { echo "Partial/existing installation: $p; stop for review";exit 1; }
done
! id avc-mcp-ssh >/dev/null 2>&1
! id avc-mcp-runtime >/dev/null 2>&1
for c in python3 curl ssh ssh-keygen sudo visudo caddy systemctl;do command -v "$c" >/dev/null;done
[[ -f $caddy && ! -L $caddy && -r /etc/ssh/ssh_host_ed25519_key.pub ]]
systemctl is-active --quiet ai-video-creator
systemctl is-active --quiet caddy
systemctl is-active --quiet ssh
curl -fsS --max-time 8 http://127.0.0.1:8091/ready >/dev/null
[[ $(awk '/MemAvailable:/ {print $2}' /proc/meminfo) -ge 180000 ]] || { echo 'Insufficient available RAM; no changes';exit 1; }
[[ $(df -Pk /opt | awk 'END {print $4}') -ge 1048576 ]] || { echo 'Insufficient disk; no changes';exit 1; }
if ss -ltnH | awk '{print $4}' | grep -Eq ':8093$';then echo 'Port 8093 occupied';exit 1;fi
tmp=$(mktemp -d /var/tmp/avc-mcp-setup.XXXXXX)
changed=0; started=0
cleanup() {
  rc=$?
  if ((rc!=0));then
    if ((changed));then
      if cmp -s "$caddy" "$tmp/Caddyfile";then cp -p /var/backups/avc-mcp/Caddyfile.before "$caddy";systemctl reload caddy || echo "Caddy restore requires review";else echo "Caddy changed concurrently; restore requires review";fi
    fi
    if ((started));then systemctl disable --now avc-mcp || true;fi
    echo 'Install incomplete. Existing API preserved; do not rerun over partial files.'
  fi
  rm -rf -- "$tmp"
}
trap cleanup EXIT
curl -fsS --max-time 12 "$issuer/.well-known/oauth-authorization-server" -o "$tmp/oauth.json"
python3 - "$tmp/oauth.json" "$issuer" <<'PY'
import json,sys
a=json.load(open(sys.argv[1]))
assert a["issuer"]==sys.argv[2]
assert "S256" in a["code_challenge_methods_supported"]
assert a.get("client_id_metadata_document_supported") is True
assert a["jwks_uri"]==sys.argv[2]+"/.well-known/jwks.json"
PY
install -d -m 0700 /var/backups/avc-mcp
cp -p "$caddy" /var/backups/avc-mcp/Caddyfile.before
# Preserve the entire existing site; insert only a disjoint path matcher.
python3 - "$caddy" "$tmp/Caddyfile" <<'PY'
import pathlib,sys
s=pathlib.Path(sys.argv[1]).read_text()
host="137-131-243-114.sslip.io {"
assert s.count(host)==1 and "avc_mcp" not in s and "8093" not in s
block="\n    @avc_mcp path /mcp /.well-known/oauth-protected-resource/mcp /.well-known/oauth-protected-resource\n    handle @avc_mcp {\n        reverse_proxy 127.0.0.1:8093\n    }\n"
pathlib.Path(sys.argv[2]).write_text(s.replace(host,host+block,1))
PY
caddy validate --config "$tmp/Caddyfile" --adapter caddyfile
useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin avc-mcp-runtime
useradd --system --no-create-home --home-dir /var/lib/avc-mcp-ssh --shell /bin/sh avc-mcp-ssh
install -d -m 0755 "$dest" /var/lib/avc-mcp-ssh /var/lib/avc-mcp-ssh/.ssh
install -d -m 0700 "$config"
for f in server.py requirements.txt test_mcp.py;do install -m 0644 "$src/$f" "$dest/$f";done
install -m 0755 "$src/avc_inspect.py" "$dest/avc_inspect.py"
install -m 0755 "$src/dispatch.sh" "$dest/dispatch.sh"
# Install wheels as the unprivileged runtime identity, then make the environment root-owned.
install -d -o avc-mcp-runtime -g avc-mcp-runtime -m 0755 "$dest/venv"
runuser -u avc-mcp-runtime -- python3 -m venv "$dest/venv"
runuser -u avc-mcp-runtime -- "$dest/venv/bin/pip" --isolated install --no-cache-dir --only-binary=:all: -r "$dest/requirements.txt"
chown -R root:root "$dest/venv"
chmod -R go-w "$dest/venv"
runuser -u avc-mcp-runtime -- env AVC_CLERK_ISSUER="$issuer" AVC_OWNER_SUB="$owner" "$dest/venv/bin/python" -B "$dest/test_mcp.py"
ssh-keygen -q -t ed25519 -N '' -C avc-mcp-loopback -f "$tmp/identity"
printf 'restrict,from="127.0.0.1",command="/opt/avc-mcp/dispatch.sh" %s\n' "$(cat "$tmp/identity.pub")" > /var/lib/avc-mcp-ssh/.ssh/authorized_keys
chmod 0644 /var/lib/avc-mcp-ssh/.ssh/authorized_keys
awk '{print "127.0.0.1 "$1" "$2}' /etc/ssh/ssh_host_ed25519_key.pub > "$config/known_hosts"
chmod 0644 "$config/known_hosts"
# The public host key is accessible to the runtime; private identity only in the root-only environment.
chmod 0755 "$config"
{
 printf 'AVC_CLERK_ISSUER=%s\nAVC_OWNER_SUB=%s\nAVC_SSH_KEY_B64=' "$issuer" "$owner"
 base64 -w0 "$tmp/identity";printf '\n'
} > "$config/environment"
chmod 0600 "$config/environment"
rm -f "$tmp/identity" "$tmp/identity.pub"
printf '%s\n' 'avc-mcp-ssh ALL=(root) NOPASSWD: /opt/avc-mcp/avc_inspect.py ssh_ping, /opt/avc-mcp/avc_inspect.py server_status, /opt/avc-mcp/avc_inspect.py resource_usage, /opt/avc-mcp/avc_inspect.py service_status, /opt/avc-mcp/avc_inspect.py read_logs, /opt/avc-mcp/avc_inspect.py worker_status, /opt/avc-mcp/avc_inspect.py queue_status, /opt/avc-mcp/avc_inspect.py backup_status, /opt/avc-mcp/avc_inspect.py health_check' > "$tmp/sudoers"
visudo -cf "$tmp/sudoers"
install -m 0440 "$tmp/sudoers" /etc/sudoers.d/avc-mcp
install -m 0644 "$src/avc-mcp.service" /etc/systemd/system/avc-mcp.service
systemctl daemon-reload
# Test real loopback SSH using the same identity and service user, without exposing the secret.
install -d -o avc-mcp-runtime -g avc-mcp-runtime -m 0700 /run/avc-mcp
set -a
source "$config/environment"
set +a
runuser -u avc-mcp-runtime -- "$dest/venv/bin/python" -B -c 'import sys;sys.path.insert(0,"/opt/avc-mcp");from server import ssh_call, _ssh_transport; print(ssh_call("ssh_ping"));print(ssh_call("queue_status")); assert _ssh_transport("id").returncode != 0; assert _ssh_transport("ssh_ping","/dev/null").returncode != 0; print("PASS: arbitrary command and untrusted host key rejected")'
unset AVC_SSH_KEY_B64 AVC_OWNER_SUB AVC_CLERK_ISSUER
started=1
systemctl enable --now avc-mcp
for i in $(seq 1 20);do
  if curl -fsS --max-time 2 http://127.0.0.1:8093/.well-known/oauth-protected-resource/mcp > "$tmp/local.json";then break;fi
  sleep 1
done
[[ -s $tmp/local.json ]]
[[ $(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' http://127.0.0.1:8093/mcp) == 401 ]]
# Never overwrite a concurrent Caddy change.
cmp -s "$caddy" /var/backups/avc-mcp/Caddyfile.before
changed=1
newcaddy=$(mktemp /etc/caddy/.avc-mcp.XXXXXX)
cat "$tmp/Caddyfile" > "$newcaddy"
chmod --reference="$caddy" "$newcaddy"
chown --reference="$caddy" "$newcaddy"
mv -f "$newcaddy" "$caddy"
systemctl reload caddy
curl -fsS --max-time 10 https://137-131-243-114.sslip.io/.well-known/oauth-protected-resource/mcp
echo
[[ $(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' https://137-131-243-114.sslip.io/mcp) == 401 ]]
curl -fsS --max-time 8 https://137-131-243-114.sslip.io/ready >/dev/null
touch "$marker"
echo 'PASS: local SSH, aggregate DB query, OAuth metadata, unauthenticated 401, existing API readiness.'
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
echo 'Authenticated ChatGPT call remains required.'
