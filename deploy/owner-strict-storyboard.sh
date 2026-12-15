#!/usr/bin/env bash
# Owner-authorized strict schema update and one bounded regeneration.
set -Eeuo pipefail
umask 077
[[ $EUID == 0 && "$(hostname)" == instance-hunter-amd-84a37a26 ]] || { echo "Instância incorreta"; exit 1; }
[[ $# == 1 && $1 == --regenerate-latest ]] || exit 2
cd /tmp
service=ai-video-creator
source_job=3f494285-d1f0-452c-b862-ee8395332d5e
base=https://raw.githubusercontent.com/pethersonzada/ai-video-creator-backend/886eb246b99379f4dab0729bee8929b62ede3fb8
current=$(readlink -f /opt/ai-video-creator/current)
[[ "$current" == /opt/ai-video-creator/* && -d "$current" ]]
[[ "$(systemctl show -p User --value "$service")" == ai-video ]]
[[ "$(readlink -f "$(systemctl show -p WorkingDirectory --value "$service")")" == "$current" ]]
systemctl is-active --quiet "$service"
exec 9>/run/lock/ai-video-ops.lock
flock -n 9 || { echo "Outra manutenção está em andamento"; exit 1; }
psql_read(){ runuser -u postgres -- psql -XAt -v ON_ERROR_STOP=1 -d ai_video -c "$1"; }
queue_safe(){ [[ "$(psql_read "SELECT count(*) FROM video_jobs WHERE status IN ('queued','running','cancel_requested')")" == 0 ]] || { echo "Fila ativa; atualização abortada"; return 1; }; }
ready(){
 for i in $(seq 1 20); do
  if curl -fsS --max-time 3 http://127.0.0.1:8091/ready 2>/dev/null | python3 -c 'import json,sys; assert json.load(sys.stdin)=={"status":"ready","release":"cinema-production-v1"}' 2>/dev/null; then return 0; fi
  sleep 1
 done
 return 1
}
work=$(mktemp -d /var/tmp/avc-compact.XXXXXX)
backup=
changed=0
cleanup(){
 rc=$?
 if ((changed)); then
  echo "Restaurando fontes anteriores"
  systemctl stop "$service" || true
  cp -a "$backup/ai_multi.py" "$backup/production.py" "$current/" || rc=1
  systemctl start "$service" || rc=1
  if ready; then echo "Rollback confirmado"; else echo "ATENÇÃO: recuperação requer verificação"; rc=1; fi
 fi
 rm -rf -- "$work"
 exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
queue_safe
ready
[[ "$(psql_read "SELECT count(*) FROM video_jobs WHERE id='$source_job' AND status='failed' AND provider='multi' AND request->'production'->>'operation'='episode'")" == 1 ]] || { echo "Tarefa de origem divergente"; exit 1; }
for n in ai_multi.py production.py; do
 [[ -f "$current/$n" && ! -L "$current/$n" ]]
 curl -fsSL --max-time 30 "$base/$n" -o "$work/$n"
done
[[ "$(git hash-object "$work/ai_multi.py")" == 6da3e59d9ae56fce0b8d8b83ef7ad332fdfe6b83 ]]
[[ "$(git hash-object "$work/production.py")" == 72e3472fd2c482a7935fd4294a972c8804658d4b ]]
"$current/.venv/bin/python" -I -c 'import pathlib,sys; [compile(pathlib.Path(p).read_bytes(),p,"exec") for p in sys.argv[1:]]' "$work/ai_multi.py" "$work/production.py"
a=$(git hash-object "$current/ai_multi.py")
p=$(git hash-object "$current/production.py")
if [[ "$a" == 6da3e59d9ae56fce0b8d8b83ef7ad332fdfe6b83 && "$p" == 72e3472fd2c482a7935fd4294a972c8804658d4b ]]; then
 echo "Backend já atualizado"
else
 [[ "$a" == 9fbfddc096ddac05d024f2316e142e5557b17e59 && "$p" == 72e3472fd2c482a7935fd4294a972c8804658d4b ]] || { echo "Fontes locais diferentes da base aprovada; abortado"; exit 1; }
 backup=$(mktemp -d /var/backups/ai-video-creator/strict-storyboard.XXXXXX)
 cp -a "$current/ai_multi.py" "$current/production.py" "$backup/"
 queue_safe
 changed=1
 systemctl stop "$service"
 queue_safe
 for n in ai_multi.py; do
  cmp -s "$current/$n" "$backup/$n"
  stage=$(mktemp --tmpdir="$current" .avc-compact.XXXXXX)
  cat "$work/$n" > "$stage"
  chown --reference="$current/$n" "$stage"
  chmod --reference="$current/$n" "$stage"
  mv -T "$stage" "$current/$n"
 done
 systemctl start "$service"
 ready
 curl -fsS --max-time 12 https://137-131-243-114.sslip.io/ready | python3 -c 'import json,sys; assert json.load(sys.stdin)=={"status":"ready","release":"cinema-production-v1"}'
 changed=0
 echo "Backend atualizado; backup das fontes: $backup"
fi
started_at=$(date -u '+%Y-%m-%d %H:%M:%S UTC')
# Use the original queue implementation and application runtime identity. No
# database credentials, provider responses, tokens or keys printed.
if ! result=$(systemd-run --quiet --wait --pipe --collect -p User=ai-video -p Group=ai-video -p "WorkingDirectory=$current" -p EnvironmentFile=/etc/ai-video-creator.env -p NoNewPrivileges=yes -p ProtectSystem=strict -p ProtectHome=yes -p PrivateTmp=yes -p RuntimeMaxSec=30 "$current/.venv/bin/python" -B - "$source_job" <<'PY'
import os,sys,uuid
from contextlib import contextmanager
import psycopg
from jobs import Queue
from ai_multi import AIError,Store
@contextmanager
def worker():
    with psycopg.connect(os.environ["DATABASE_URL"],connect_timeout=4,options="-c statement_timeout=4000") as db:
        db.execute("SELECT set_config('app.worker','yes',true)")
        yield db
@contextmanager
def tenant(uid):
    with psycopg.connect(os.environ["DATABASE_URL"],connect_timeout=4,options="-c statement_timeout=4000") as db:
        db.execute("SELECT set_config('app.account_id',%s,true)",(str(uid),))
        yield db
try:
    source=uuid.UUID(sys.argv[1])
    key=uuid.uuid5(uuid.NAMESPACE_URL,"avc-regenerate:"+str(source))
    with worker() as db:
        row=db.execute("SELECT account_id,status,request->'production'->>'target' FROM video_jobs WHERE id=%s AND request->'production'->>'operation'='episode'",(source,)).fetchone()
        if not row or row[1]!="failed":raise ValueError("source")
        uid,_,target=row
        existing=db.execute("SELECT id FROM video_jobs WHERE account_id=%s AND idempotency_key=%s",(uid,key)).fetchone()
        if existing:
            print("JOB_ID="+str(existing[0]));sys.exit(0)
        latest=db.execute("SELECT id FROM video_jobs WHERE account_id=%s ORDER BY created_at DESC LIMIT 1",(uid,)).fetchone()
        if not latest or latest[0]!=source:raise ValueError("source no longer latest")
    candidates=Store(lambda:tenant(uid),uid).candidates()
    if target not in (None,"auto","groq") or not any(p=="groq" for p,m in candidates):
        print("Groq não elegível neste momento; nenhuma tarefa criada.",file=sys.stderr);sys.exit(3)
    with tenant(uid) as db:
        row=db.execute("SELECT rpm,rpd FROM byok_provider_config WHERE provider='groq'").fetchone()
        minute,day=db.execute("SELECT count(*) FILTER(WHERE created_at>now()-interval '1 minute'),count(*) FROM byok_calls WHERE provider='groq' AND created_at>now()-interval '1 day'").fetchone()
        total=db.execute("SELECT count(*) FROM byok_calls WHERE created_at>now()-interval '1 day'").fetchone()[0]
        if not row or minute>=row[0] or day>=row[1] or total>=60:
            print("Cota local indisponível; nenhuma tarefa criada.",file=sys.stderr);sys.exit(3)
    new=Queue(worker).regenerate(uid,source)
    if not new:raise ValueError("regeneration unavailable")
    print("JOB_ID="+str(new["id"]))
except AIError as e:
    print("Regeneração recusada: "+e.code,file=sys.stderr);sys.exit(4)
except Exception as e:
    print("Regeneração não confirmada: "+type(e).__name__,file=sys.stderr);sys.exit(5)
PY
); then
 echo "Backend atualizado; regeneração não confirmada. Não repita sem verificar a fila."
 exit 1
fi
job=$(printf '%s\n' "$result" | sed -n 's/^JOB_ID=//p' | tail -1)
[[ "$job" =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]]
echo "Tarefa de cenas: $job"
flock -u 9
last=""
for i in $(seq 1 90); do
 status=$(psql_read "SELECT status||'|'||coalesce(error_code,'') FROM video_jobs WHERE id='$job'")
 if [[ "$status" != "$last" ]]; then echo "$status"; last=$status; fi
 case "$status" in succeeded\|*|failed\|*|cancelled\|*|interrupted\|*) break;; esac
 sleep 2
done
echo "Resultado atual:"
psql_read "SELECT id,status,attempt,error_code FROM video_jobs WHERE id='$job'"
echo "Diagnóstico seguro:"
journalctl -u "$service" --since "$started_at" --no-pager -o cat | grep -E 'production_attempt_failed provider=|job_failed id='"$job" || true
echo "APK e canal de atualização preservados."
