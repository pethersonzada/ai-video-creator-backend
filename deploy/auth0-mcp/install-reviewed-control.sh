#!/usr/bin/env bash
# Local owner-only one-time upgrade of the existing fixed MCP control plane.
# Does not deploy backend, submit generation, change OAuth or change APK/Caddy.
set -Eeuo pipefail
umask 077
[[ $EUID == 0 && -t 0 && "$(hostname)" == instance-hunter-amd-84a37a26 && $# == 1 && $1 == --install ]] || { echo 'Instância/terminal inválido';exit 2; }
cd /tmp
repo=pethersonzada/ai-video-creator-backend
revision=b42f102af45b1e922d28af93815b1c01b27fde6b
runid=49715868630
dest=/opt/avc-auth0-mcp
conf=/etc/avc-auth0-mcp
origin=https://137-131-243-114.sslip.io
work=$(mktemp -d /var/tmp/avc-review-control.XXXXXX)
changed=0;backup=
cleanup(){
 rc=$?
 set +e
 if ((changed));then
  echo 'Restaurando controle MCP anterior'
  systemctl stop avc-auth0-mcp.service avc-admin-broker.socket
  for f in broker.py operations.py maintenance.sh;do cp -a "$backup/$f" "$dest/$f" || rc=1;done
  rm -f -- "$dest/release_control.py" "$conf/backend-release.json"
  systemctl start avc-admin-broker.socket avc-auth0-mcp.service || rc=1
  systemctl is-active --quiet avc-auth0-mcp.service avc-admin-broker.socket || rc=1
  curl -fsS --max-time 5 "$origin/ready" >/dev/null || rc=1
 fi
 rm -rf -- "$work"
 exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
for dir in "$dest" "$conf" /var/lib/avc-admin-control;do
 [[ -d "$dir" && ! -L "$dir" && $(stat -c %u "$dir") == 0 ]]
done
curl -fsS --max-time 20 "https://api.github.com/repos/$repo/actions/runs/$runid" -o "$work/run.json"
python3 - "$work/run.json" "$revision" "$repo" <<'PY'
import json,sys
d=json.load(open(sys.argv[1]))
assert d["head_sha"]==sys.argv[2] and d["head_repository"]["full_name"]==sys.argv[3]
assert d["head_branch"]=="infra/avc-reviewed-release" and d["status"]=="completed" and d["conclusion"]=="success"
assert d["path"].split("@")[0]==".github/workflows/avc-reviewed-release.yml"
PY
declare -A hashes=(
 [broker.py]=c5dcaf2c996dce8c492550674ab02007fbcd3d8b
 [operations.py]=396d8ab072ea8e54e7dc7108cc97d936502528c5
 [maintenance.sh]=b1d33b5b044ab2102261db25a5d08921de4a96de
 [release_control.py]=320497040de8549074f82e002f359b4f6982f80b
 [backend-release.json]=5e3924b983061fa1615ab9a537eb5a1979d61282
)
for f in "${!hashes[@]}";do
 curl -fsS --max-time 30 "https://raw.githubusercontent.com/$repo/$revision/deploy/auth0-mcp/$f" -o "$work/$f"
 [[ $(git hash-object "$work/$f") == "${hashes[$f]}" ]]
done
bash -n "$work/maintenance.sh"
python3 -I - "$work" <<'PY'
import pathlib,sys
for f in ("broker.py","operations.py","release_control.py"):
 p=pathlib.Path(sys.argv[1])/f;compile(p.read_bytes(),f,"exec")
PY
check_public(){
 systemctl is-active --quiet avc-auth0-mcp.service avc-admin-broker.socket &&
 [[ $(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "$origin/infra/mcp") == 401 ]] &&
 curl -fsS --max-time 5 "$origin/ready" >/dev/null
}
if [[ -f "$conf/backend-release.json" && -f "$dest/release_control.py" ]];then
 for f in broker.py operations.py maintenance.sh release_control.py;do [[ $(git hash-object "$dest/$f") == "${hashes[$f]}" ]];done
 [[ $(git hash-object "$conf/backend-release.json") == "${hashes[backend-release.json]}" ]]
 check_public
 echo 'Controle exato já instalado; nenhuma alteração.';exit 0
fi
[[ ! -e "$conf/backend-release.json" && ! -L "$conf/backend-release.json" && ! -e "$dest/release_control.py" && ! -L "$dest/release_control.py" ]]
declare -A old=(
 [broker.py]=a423eeeb2e96e4694a98d1e8b359a9ec7b60809665f1fc12ce95b5bd00674f10
 [operations.py]=6110eb096e331c5a30ea568acabb603a625006d5f8856b1bfffabf2f680639ea
 [maintenance.sh]=cbd69e663359c8a4ebab4a58dbba0d3c12c0f89c4a265483fd4fce99971f71a3
)
for f in "${!old[@]}";do
 [[ -f "$dest/$f" && ! -L "$dest/$f" && $(stat -c %u "$dest/$f") == 0 ]]
 [[ $(sha256sum "$dest/$f"|cut -d' ' -f1) == "${old[$f]}" ]]
done
check_public
echo 'Controle MCP: instala manifesto restrito ao backend 321c083d, com rollback. Não atualiza backend nem gera vídeo.'
read -r -p 'Digite ATIVAR-CONTROLE-AVC-321c083d: ' answer
[[ "$answer" == ATIVAR-CONTROLE-AVC-321c083d ]]
exec 9>/run/lock/ai-video-ops.lock
flock -n 9
for u in restart backup deploy rollback;do
 state=$(systemctl show "avc-admin-$u.service" -p ActiveState --value)
 [[ $state == inactive || $state == failed ]]
done
backup=$(mktemp -d /var/backups/avc-auth0-mcp/reviewed-control.XXXXXX)
for f in "${!old[@]}";do cp -a "$dest/$f" "$backup/$f";done
# Preserve exact bytes of the existing distribution manifest and render page.
for path in android-updates/experimental/manifest.json android-updates/stable/manifest.json avc-render/atelier/device.html;do
 name=$(printf '%s' "$path"|tr / _)
 curl -sS --max-time 5 -o "$work/$name.before" -w '%{http_code}' "$origin/$path" > "$work/$name.status"
done
changed=1
systemctl stop avc-auth0-mcp.service avc-admin-broker.socket
exec 8>/var/lib/avc-admin-control/ticket.lock
flock -n 8
for f in "${!old[@]}";do [[ $(sha256sum "$dest/$f"|cut -d' ' -f1) == "${old[$f]}" ]];done
install -o root -g root -m 0644 "$work/broker.py" "$work/operations.py" "$work/release_control.py" "$dest/"
install -o root -g root -m 0750 "$work/maintenance.sh" "$dest/maintenance.sh"
install -o root -g root -m 0600 "$work/backend-release.json" "$conf/backend-release.json"
flock -u 8
systemctl start avc-admin-broker.socket avc-auth0-mcp.service
ok=0
for i in $(seq 1 15);do if check_public;then ok=1;break;fi;sleep 1;done
[[ $ok == 1 ]]
runuser -u avc-auth0-mcp -- "$dest/venv/bin/python" -B - <<'PY'
import json,socket
with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
 s.settimeout(15);s.connect("/run/avc-admin-broker.sock")
 s.sendall(b'{"token":"invalid","kind":"read","operation":"queue_status"}\n');s.shutdown(socket.SHUT_WR)
 data=b""
 while True:
  block=s.recv(4096)
  if not block:break
  data+=block;assert len(data)<=65536
 assert json.loads(data)["ok"] is False
PY
for path in android-updates/experimental/manifest.json android-updates/stable/manifest.json avc-render/atelier/device.html;do
 name=$(printf '%s' "$path"|tr / _)
 curl -sS --max-time 5 -o "$work/$name.after" -w '%{http_code}' "$origin/$path" > "$work/$name.status.after"
 cmp -s "$work/$name.before" "$work/$name.after"
 cmp -s "$work/$name.status" "$work/$name.status.after"
done
changed=0
echo "Controle MCP atualizado; backend, canais e renderizador intactos. Backup: $backup"
echo 'Próxima ação: prepare_operation(deploy_backend) pelo MCP; confirme somente a revisão 321c083d.'
