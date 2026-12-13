#!/usr/bin/env bash
# Owner-operated maintenance. Pinned reviewed release only. No Caddy or Vercel changes.
set +x
set -euo pipefail
umask 077
[[ $EUID == 0 && -t 0 && $# == 1 ]] || { echo 'Uso: sudo bash activate-candidate.sh DIRETORIO_BACKEND';exit 1; }
bundle="$(realpath "$1")"
archive="$bundle/backend-candidate.tar"
expected=7fa5ae36cb6f26953a85ee8ec0fcaf1cbe849d49223446a8265606f136071549
revision=40ad51aecee7ff38e49bc6485f4bcc185ecce427
[[ "$(cat "$bundle/revision.txt")" == "$revision" ]]
printf '%s  %s\n' "$expected" "$archive" | sha256sum -c
# Only reviewed archive, not arbitrary remote tar.
scriptdir="$(cd "$(dirname "$0")" && pwd)"
bash "$scriptdir/candidate-preflight.sh"
base=/opt/ai-video-creator
current="$base/current"
envfile=/etc/ai-video-creator.env
[[ -d "$current" && -f "$current/app.py" ]]
[[ "$(systemctl show ai-video-creator -p User --value)" == ai-video ]]
[[ "$(systemctl show ai-video-creator -p WorkingDirectory --value)" == "$current" ]]
[[ "$(systemctl show ai-video-creator -p MemoryMax --value)" == 268435456 ]] || { echo 'MemoryMax diferente do limite revisado; abortado.';exit 1; }
[[ "$(df -Pk /opt | awk 'NR==2{print $4}')" -ge 2097152 ]]
dbsize="$(runuser -u postgres -- psql -XAt -v ON_ERROR_STOP=1 -d ai_video -c "SELECT pg_database_size(current_database())")"
[[ "$dbsize" =~ ^[0-9]+$ && "$dbsize" -le 134217728 ]] || { echo 'Banco maior que 128 MiB; faça restore em ambiente privado separado.';exit 1; }
command -v flock >/dev/null
exec 9>/run/lock/ai-video-ops.lock
flock -n 9
echo 'A janela vai parar um serviço, verificar backup por restauração e aplicar três migrações aditivas.'
echo 'Feche o estúdio e confirme que nenhum usuário está produzindo. Não haverá mudança em Caddy/Vercel.'
read -r -p 'Digite ATIVAR-40ad51a para autorizar a janela: ' answer
[[ "$answer" == ATIVAR-40ad51a ]] || exit 1
stamp="$(date -u +%Y%m%dT%H%M%SZ)-$$"
stage="$base/candidate-$revision-$stamp"
previous="$base/previous-$stamp"
backupdir="/var/backups/ai-video-creator/$stamp"
scratch="avc_restore_$(date +%s)_$$"
tmp="$(mktemp -d "$base/.candidate-backup.XXXXXX")"
stopped=0;switched=0;envchanged=0;created=0;ok=0
cleanup(){
 code=$?
 set +e
 if [[ "$created" == 1 ]];then runuser -u postgres -- dropdb --if-exists "$scratch" >/dev/null;fi
 if [[ "$ok" != 1 && "$stopped" == 1 ]];then
  echo 'Falha: restaurando código e configuração anteriores; SQL aditivo permanece.'
  systemctl stop ai-video-creator
  if [[ "$switched" == 1 && -L "$current" && "$(readlink "$current")" == "$stage" ]];then rm -- "$current";fi
  if [[ -e "$previous" || -L "$previous" ]];then
   if [[ ! -e "$current" && ! -L "$current" ]];then mv -T -- "$previous" "$current";else echo 'Caminho current inesperado: intervenção local necessária.';fi
  fi
  if [[ "$envchanged" == 1 ]];then install -o root -g root -m 0600 "$tmp/old.env" "$envfile";fi
  systemctl start ai-video-creator
  curl -fsS --max-time 5 http://127.0.0.1:8091/ready || echo 'ATENÇÃO: prontidão anterior não confirmada.'
 fi
 rm -rf -- "$tmp"
 exit "$code"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
# Stage code while old service continues. No duplicate server. Binary wheels only, no compilation.
umask 022
install -d -o ai-video -g ai-video -m 0755 "$stage"
tar --no-same-owner --no-same-permissions -xf "$archive" -C "$stage"
runuser -u ai-video -- python3 -m venv "$stage/.venv"
runuser -u ai-video -- "$stage/.venv/bin/python" -m pip install --no-cache-dir --only-binary=:all: -r "$stage/requirements.txt" >/dev/null
runuser -u ai-video -- "$stage/.venv/bin/python" -m compileall -q "$stage"
chown -R root:root "$stage";chmod 0755 "$stage"
runuser -u ai-video -- "$stage/.venv/bin/python" -c 'import fastapi, psycopg, jwt, cryptography, argon2'
umask 077
active_jobs(){ runuser -u postgres -- psql -XAt -v ON_ERROR_STOP=1 -d ai_video -c "SELECT count(*) FROM video_jobs WHERE status IN ('queued','running','cancel_requested')";}
[[ "$(active_jobs)" == 0 ]] || { echo 'Fila não vazia, janela cancelada.';exit 1; }
stopped=1
systemctl stop ai-video-creator
[[ "$(active_jobs)" == 0 ]] || { echo 'Uma tarefa começou durante a parada; reativando revisão anterior.';exit 1; }
# Encrypted backup; plaintext only in root-owned temporary directory, removed on exit.
install -d -m 0700 "$backupdir" "$tmp/verify"
cp -p "$envfile" "$tmp/old.env"
cp -p /etc/caddy/Caddyfile "$tmp/Caddyfile"
readlink -f "$current" > "$tmp/previous-path.txt"
runuser -u postgres -- pg_dump -Fc ai_video > "$tmp/database.dump"
export GPG_TTY="$(tty)"
echo 'Escolha uma senha forte de backup e guarde-a fora da VM.'
tar -C "$tmp" -cf - database.dump old.env Caddyfile previous-path.txt | gpg --symmetric --cipher-algo AES256 -o "$backupdir/backup.tar.gpg"
(cd "$backupdir";sha256sum backup.tar.gpg > SHA256SUMS;sha256sum -c SHA256SUMS)
gpg --decrypt "$backupdir/backup.tar.gpg" | tar -C "$tmp/verify" -xf -
for file in database.dump old.env Caddyfile previous-path.txt;do cmp -s "$tmp/$file" "$tmp/verify/$file";done
# Small isolated restore within existing PostgreSQL, with app stopped; no second daemon.
runuser -u postgres -- createdb -T template0 "$scratch";created=1
runuser -u postgres -- pg_restore --exit-on-error --single-transaction --dbname="$scratch" < "$tmp/verify/database.dump"
counts(){ runuser -u postgres -- psql -XAt -v ON_ERROR_STOP=1 -d "$1" -c "SELECT count(*) FROM accounts; SELECT count(*) FROM projects; SELECT count(*) FROM byok_provider_config; SELECT count(*) FROM video_jobs;";}
counts ai_video > "$tmp/original-counts"
counts "$scratch" > "$tmp/restored-counts"
diff "$tmp/original-counts" "$tmp/restored-counts"
runuser -u postgres -- dropdb "$scratch";created=0
echo "Backup criptografado restaurado e contagens conferidas: $backupdir"
for migration in 005_production.sql 006_google_oidc.sql 007_account_identity.sql;do
 runuser -u postgres -- psql -X -v ON_ERROR_STOP=1 -d ai_video < "$stage/$migration"
done
runuser -u postgres -- psql -X -v ON_ERROR_STOP=1 -d ai_video <<'SQL'
GRANT SELECT,INSERT,UPDATE,DELETE ON external_identities,oauth_transactions,oauth_enrollments,production_series,production_ideas TO "ai-video";
DO $$ BEGIN
 IF EXISTS (SELECT FROM pg_roles WHERE rolname='ai-video' AND (rolsuper OR rolbypassrls)) THEN RAISE EXCEPTION 'unsafe runtime role'; END IF;
 IF (SELECT count(*) FROM pg_class WHERE relnamespace='public'::regnamespace AND relname IN ('projects','video_jobs','byok_provider_config','byok_calls','byok_cache','byok_ratings','production_series','production_ideas') AND relrowsecurity AND relforcerowsecurity AND pg_get_userbyid(relowner)<>'ai-video')<>8 THEN RAISE EXCEPTION 'unsafe tenant tables'; END IF;
END $$;
SQL
# Edit only the CORS setting; never print or source the environment file.
envchanged=1
python3 - "$envfile" <<'PY'
import os,pathlib,re,sys,tempfile
p=pathlib.Path(sys.argv[1]);data=p.read_text()
pattern=r'(?m)^[ \t]*APP_ORIGINS[ \t]*=.*$'
matches=list(re.finditer(pattern,data))
assert len(matches)<=1,'Duplicate APP_ORIGINS'
line='APP_ORIGINS="https://ai-video-creator-pearl.vercel.app https://localhost"'
new=re.sub(pattern,lambda _:line,data) if matches else data.rstrip('\n')+'\n'+line+'\n'
fd,name=tempfile.mkstemp(dir=p.parent,prefix='.avc-env-')
try:
 with os.fdopen(fd,'w') as f:f.write(new);f.flush();os.fsync(f.fileno())
 os.chmod(name,0o600);os.replace(name,p)
finally:
 if os.path.exists(name):os.unlink(name)
PY
mv -T -- "$current" "$previous"
ln -s "$stage" "$current"
switched=1
systemctl start ai-video-creator
for i in $(seq 1 30);do
 if curl -fsS --max-time 3 http://127.0.0.1:8091/ready > "$tmp/ready.json" 2>/dev/null && python3 -c 'import json,sys;assert json.load(open(sys.argv[1]))=={"status":"ready","release":"cinema-production-v1"}' "$tmp/ready.json" 2>/dev/null;then break;fi
 sleep 1
done
python3 -c 'import json,sys;assert json.load(open(sys.argv[1]))=={"status":"ready","release":"cinema-production-v1"}' "$tmp/ready.json"
curl -fsS --max-time 8 https://137-131-243-114.sslip.io/api/auth/capabilities | python3 -c 'import sys,json;assert json.load(sys.stdin)["emailRegistration"] is True'
[[ "$(curl -sS --max-time 8 -o /dev/null -w '%{http_code}' https://137-131-243-114.sslip.io/api/auth/status)" == 401 ]]
for origin in https://localhost https://ai-video-creator-pearl.vercel.app;do
 curl -fsS --max-time 8 -X OPTIONS -H "Origin: $origin" -H 'Access-Control-Request-Method: POST' -H 'Access-Control-Request-Headers: authorization,content-type' -D "$tmp/headers" -o /dev/null https://137-131-243-114.sslip.io/api/auth/login
 grep -Fqi "access-control-allow-origin: $origin" "$tmp/headers"
done
systemctl show ai-video-creator -p MemoryCurrent -p MemoryMax -p MainPID
ok=1
echo "Candidato ativo. Revisão anterior preservada: $previous"
echo "Backup verificado: $backupdir. Copie a versão criptografada para fora da VM."
echo 'Caddy, WebApp e App Links não alterados. Faça login real antes de avançar.'
