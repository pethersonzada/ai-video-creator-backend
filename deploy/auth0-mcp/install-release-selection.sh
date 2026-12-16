#!/bin/bash
# Install the narrowly scoped remote release selection adapter, not a backend release.
set -Eeuo pipefail
umask 077
[[ $EUID == 0 && -t 0 && $(hostname) == instance-hunter-amd-84a37a26 && $# == 0 ]]
repo=pethersonzada/ai-video-creator-backend
revision=8f4c1103be1e910df36d221f76fe1e08d21411ee
runid=49793647836
dest=/opt/avc-auth0-mcp
conf=/etc/avc-auth0-mcp
state=/var/lib/avc-admin-control
url=https://137-131-243-114.sslip.io
work=$(mktemp -d /var/tmp/avc-selection.XXXXXX)
chmod 0755 "$work"
changed=0;backup=
files=(admin_tools.py broker.py operations.py release_control.py)
cleanup(){
 rc=$?
 set +e
 if ((changed));then
  systemctl stop avc-auth0-mcp.service avc-admin-broker.socket
  for f in "${files[@]}";do cp -a "$backup/$f" "$dest/$f" || rc=1;done
  rm -f "$dest/release_selection.py"
  systemctl start avc-admin-broker.socket avc-auth0-mcp.service || rc=1
  echo "Restored prior MCP files; check service readiness."
 fi
 rm -rf "$work"
 exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
for dir in "$dest" "$conf" "$state";do
 [[ -d "$dir" && ! -L "$dir" && $(stat -c %u "$dir") == 0 ]]
done
curl -fsS --max-time 20 "https://api.github.com/repos/$repo/actions/runs/$runid" -o "$work/ci.json"
python3 - "$work/ci.json" "$revision" "$repo" <<'PY'
import json,sys
r=json.load(open(sys.argv[1]))
assert r["head_sha"]==sys.argv[2] and r["head_repository"]["full_name"]==sys.argv[3]
assert r["status"]=="completed" and r["conclusion"]=="success" and r["head_branch"]=="infra/avc-reviewed-release"
assert r["path"].split("@")[0]==".github/workflows/avc-reviewed-release.yml"
PY
declare -A hashes=(
 [admin_tools.py]=f2978fcd331bf104c443dd8fef28f294fe112d6b
 [broker.py]=06b4950154b485b0eed7bc6dbee8554e9f07eaa2
 [operations.py]=4f7358fdfdf00795b3f8b4e461f98947790889f0
 [release_control.py]=a19fdababc9215060078d9dc84b7a8973e345b30
 [release_selection.py]=6459a201266a1a1f1b0d1e179efc325b76c42bd5
 [server.py]=9f7f20f5f6cda100ae83eed2464e76ccde4833d3
 [policy.py]=97be5784ecd3a3cf7cf8bc0066bcd9eeb9be52b0
 [patch_caddy.py]=cdc82af4fa74a87acb0b9b673aaf2d629f7fb311
 [patch_nginx.py]=87db112d3477a7a7dd8619ef624c62e4b2b34549
 [test_admin.py]=5fb7394ffdfd458b0a63461e9946ae44cbfae3f3
 [test_release_control.py]=68f638cdede67b3a0692ced5feabf300705b6d36
 [test_server.py]=665e3cb7eeb4878ef0e4226cbded27da54e5602d
 [test_policy.py]=b841ca4cd75b2b66d7b5f3a50ceb0c82d7bb73b2
 [test_nginx.py]=a035118b280a6f472d82cd1ec8a3f39a787d0066
 [backend-release.json]=5e3924b983061fa1615ab9a537eb5a1979d61282
)
for f in "${!hashes[@]}";do
 curl -fsS --max-time 30 "https://raw.githubusercontent.com/$repo/$revision/deploy/auth0-mcp/$f" -o "$work/$f"
 [[ $(git hash-object "$work/$f") == "${hashes[$f]}" ]]
 chmod 0644 "$work/$f"
done
declare -A old=(
 [admin_tools.py]=27ad174d061e04c23bb0e6649bc684548312a9a9
 [broker.py]=c5dcaf2c996dce8c492550674ab02007fbcd3d8b
 [operations.py]=396d8ab072ea8e54e7dc7108cc97d936502528c5
 [release_control.py]=320497040de8549074f82e002f359b4f6982f80b
)
[[ $(git hash-object "$conf/backend-release.json") == 5e3924b983061fa1615ab9a537eb5a1979d61282 ]]
[[ ! -e "$state/selected-release.json" && ! -L "$state/selected-release.json" ]]
[[ ! -e "$dest/release_selection.py" && ! -L "$dest/release_selection.py" ]]
for f in "${files[@]}";do
 [[ -f "$dest/$f" && ! -L "$dest/$f" && $(stat -c %u "$dest/$f") == 0 ]]
 [[ $(git hash-object "$dest/$f") == "${old[$f]}" ]]
done
cd "$work"
runuser -u avc-auth0-mcp -- "$dest/venv/bin/python" -B -m unittest -v test_release_control test_admin test_policy test_server test_nginx
ready(){
 systemctl is-active --quiet avc-auth0-mcp.service &&
 systemctl is-active --quiet avc-admin-broker.socket &&
 [[ $(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "$url/infra/mcp") == 401 ]] &&
 curl -fsS --max-time 5 "$url/ready" >/dev/null
}
ready
echo 'Add remote selection of exact backend source manifests; separate selection and deploy confirmations. No backend change.'
read -r -p 'Digite ATIVAR-SELECAO-AVC: ' answer
[[ $answer == ATIVAR-SELECAO-AVC ]]
exec 9>/run/lock/ai-video-ops.lock
flock -n 9
exec 8>"$state/ticket.lock"
flock -n 8
for u in restart backup deploy rollback;do
 s=$(systemctl show "avc-admin-$u.service" -p ActiveState --value)
 [[ $s == inactive || $s == failed ]]
done
backup=$(mktemp -d /var/backups/avc-auth0-mcp/selection.XXXXXX)
for f in "${files[@]}";do
 [[ $(git hash-object "$dest/$f") == "${old[$f]}" ]]
 cp -a "$dest/$f" "$backup/"
done
changed=1
systemctl stop avc-auth0-mcp.service avc-admin-broker.socket
for f in "${files[@]}" release_selection.py;do
 install -o root -g root -m 0644 "$work/$f" "$dest/$f"
done
flock -u 8
systemctl start avc-admin-broker.socket avc-auth0-mcp.service
ok=0
for i in $(seq 1 15);do if ready;then ok=1;break;fi;sleep 1;done
[[ $ok == 1 ]]
changed=0
echo "PASS: remote release selection installed; backup $backup; backend unchanged."
echo 'Refresh MCP tools, then verify release_status. Existing reviewed release remains selected.'
