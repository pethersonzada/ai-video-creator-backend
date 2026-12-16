#!/bin/bash
# Root-only entry point for fixed maintenance units. No caller arguments except enum.
set -Eeuo pipefail
umask 077
[[ $EUID == 0 && $(hostname) == instance-hunter-amd-84a37a26 && $# == 1 ]] || exit 2
cd /tmp
op=$1
current=$(readlink -f /opt/ai-video-creator/current)
[[ "$current" == /opt/ai-video-creator/* && -d "$current" ]]
[[ "$(systemctl show -p User --value ai-video-creator)" == ai-video ]]
[[ "$(readlink -f "$(systemctl show -p WorkingDirectory --value ai-video-creator)")" == "$current" ]]
# The pinned deploy script has its own lock and idempotent queue safeguards.
if [[ $op == deploy ]];then
 [[ "$(git hash-object /opt/avc-auth0-mcp/owner-strict-storyboard.sh)" == 11ffe751e84a4219b48d65126844ce045a70eda2 ]]
 exec /bin/bash /opt/avc-auth0-mcp/owner-strict-storyboard.sh --regenerate-latest
fi
exec 9>/run/lock/ai-video-ops.lock
flock -n 9 || { echo "Maintenance busy";exit 1; }
idle(){
 [[ "$(runuser -u postgres -- psql -XAt -v ON_ERROR_STOP=1 -d ai_video -c "SELECT count(*) FROM video_jobs WHERE status IN ('queued','running','cancel_requested')")" == 0 ]]
}
ready(){
 for i in $(seq 1 12);do
  if curl -fsS --max-time 3 -H 'Connection: close' http://127.0.0.1:8091/ready | python3 -c 'import json,sys;assert json.load(sys.stdin).get("status")=="ready"' >/dev/null 2>&1 &&
     curl -fsS --max-time 4 -H 'Connection: close' https://137-131-243-114.sslip.io/ready >/dev/null 2>&1;then return 0;fi
  sleep 2
 done
 return 1
}
case "$op" in
 restart)
  systemctl is-active --quiet ai-video-creator
  idle || { echo "Active jobs; refused";exit 1; }
  systemctl restart ai-video-creator
  ready
  echo "Restart readiness confirmed"
  ;;
 backup)
  command -v gpg >/dev/null
  key=/etc/avc-auth0-mcp/backup-passphrase
  [[ -f "$key" && ! -L "$key" && $(stat -c '%a:%u' "$key") == 600:0 ]]
  dest=/var/backups/ai-video-creator/mcp
  install -d -m 0700 "$dest"
  [[ $(df -Pk "$dest" | awk 'END {print $4}') -ge 1048576 ]]
  tmp=$(mktemp -d "$dest/.pending.XXXXXX")
  trap 'gpgconf --kill gpg-agent >/dev/null 2>&1 || true; rm -rf -- "$tmp"' EXIT
  export GNUPGHOME="$tmp/gnupg"
  install -d -m 0700 "$GNUPGHOME"
  # A consistent database dump streamed into encryption; no plaintext dump on disk.
  runuser -u postgres -- pg_dump -Fc --no-owner --no-privileges ai_video 2>"$tmp/dump.err" |
    gpg --batch --yes --no-tty --pinentry-mode loopback --passphrase-file "$key" --symmetric --cipher-algo AES256 --output "$tmp/ai_video.gpg" 2>"$tmp/gpg.err"
  [[ -s "$tmp/ai_video.gpg" ]]
  gpg --batch --no-tty --pinentry-mode loopback --passphrase-file "$key" --decrypt "$tmp/ai_video.gpg" 2>"$tmp/check.err" |
    { pg_restore --list >/dev/null 2>"$tmp/list.err"; cat >/dev/null; }
  name=ai_video-$(date -u +%Y%m%dT%H%M%SZ)-$(openssl rand -hex 4).gpg
  mv -T "$tmp/ai_video.gpg" "$dest/$name"
  echo "Encrypted backup created; archive catalog checked. Restore not tested."
  ;;
 rollback)
  systemctl is-active --quiet ai-video-creator
  idle || { echo "Active jobs; refused";exit 1; }
  [[ "$(git hash-object "$current/ai_multi.py")" == 6da3e59d9ae56fce0b8d8b83ef7ad332fdfe6b83 ]]
  [[ "$(git hash-object "$current/production.py")" == 72e3472fd2c482a7935fd4294a972c8804658d4b ]]
  prior=
  for f in /var/backups/ai-video-creator/strict-storyboard.*/ai_multi.py;do
   [[ -f "$f" && ! -L "$f" && $(stat -c %u "$(dirname "$f")") == 0 ]] || continue
   if [[ "$(git hash-object "$f")" == 9fbfddc096ddac05d024f2316e142e5557b17e59 ]];then prior=$f;break;fi
  done
  [[ -n "$prior" ]] || { echo "Exact rollback backup unavailable";exit 1; }
  save=$(mktemp -d /var/backups/ai-video-creator/mcp-rollback.XXXXXX)
  cp -a "$current/ai_multi.py" "$save/"
  changed=0
  recover(){
   rc=$?
   if ((changed));then
    systemctl stop ai-video-creator || true
    cp -a "$save/ai_multi.py" "$current/ai_multi.py" || rc=1
    systemctl start ai-video-creator || rc=1
    ready || rc=1
   fi
   exit "$rc"
  }
  trap recover EXIT
  idle
  changed=1
  systemctl stop ai-video-creator
  idle
  stage=$(mktemp --tmpdir="$current" .avc-rollback.XXXXXX)
  cat "$prior" > "$stage"
  chown --reference="$current/ai_multi.py" "$stage"
  chmod --reference="$current/ai_multi.py" "$stage"
  mv -T "$stage" "$current/ai_multi.py"
  systemctl start ai-video-creator
  ready
  changed=0
  echo "Source rollback confirmed; database and jobs retained"
  ;;
 *) exit 2;;
esac
