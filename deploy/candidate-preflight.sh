#!/usr/bin/env bash
# Read-only. Does not print secret values, alter services, or change database.
set +x
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo 'Execute com sudo no Termius.';exit 1; }
for cmd in python3 systemctl runuser psql pg_dump pg_restore gpg sha256sum caddy curl;do command -v "$cmd" >/dev/null||{ echo "Falta: $cmd";exit 1; };done
echo '=== Sistema e recursos ==='
. /etc/os-release
printf '%s %s / %s\n' "$ID" "$VERSION_ID" "$(uname -m)"
python3 --version
free -m
df -h / /opt
systemctl is-active ai-video-creator postgresql caddy
systemctl show ai-video-creator -p MainPID -p MemoryCurrent -p MemoryMax -p User -p WorkingDirectory
echo '=== Configuração (sem valores) ==='
python3 - <<'PY'
import base64,pathlib,shlex,stat
p=pathlib.Path('/etc/ai-video-creator.env')
assert p.is_file() and p.stat().st_uid==0 and not (stat.S_IMODE(p.stat().st_mode)&0o077),'EnvironmentFile deve ser privado e root-owned'
data={}
for line in p.read_text().splitlines():
 line=line.strip()
 if not line or line.startswith(('#',';')):continue
 k,v=line.split('=',1)
 if v.startswith(("'",'"')):
  values=shlex.split(v);assert len(values)==1,'Sintaxe de ambiente não suportada'
  v=values[0]
 data[k.strip()]=v
try:valid=len(base64.b64decode(data.get('BYOK_MASTER_KEY',''),validate=True))==32
except Exception:valid=False
print('BYOK key format:', 'OK' if valid else 'FAIL')
google=bool(data.get('GOOGLE_CLIENT_ID','').endswith('.apps.googleusercontent.com') and data.get('GOOGLE_CLIENT_SECRET') and data.get('GOOGLE_REDIRECT_URI')=='https://ai-video-creator-pearl.vercel.app/oauth-google.html')
print('Google OAuth config:', 'OK' if google else 'PENDING')
origins=set(data.get('APP_ORIGINS','').split())
print('CORS Web + Android:', 'OK' if origins=={'https://ai-video-creator-pearl.vercel.app','https://localhost'} else 'REVIEW')
assert valid,'Preserve/recupere a chave BYOK original antes de prosseguir'
PY
echo '=== PostgreSQL (contagens, sem conteúdo) ==='
runuser -u postgres -- psql -X -v ON_ERROR_STOP=1 -d ai_video <<'SQL'
SELECT current_database(),current_setting('server_version');
SELECT rolname,rolsuper,rolbypassrls FROM pg_roles WHERE rolname='ai-video';
SELECT relname,relrowsecurity,relforcerowsecurity,pg_get_userbyid(relowner) AS owner FROM pg_class WHERE relname IN ('projects','video_jobs','byok_provider_config','byok_calls','byok_cache','byok_ratings','production_series','production_ideas') AND relnamespace='public'::regnamespace;
SELECT count(*) AS active_jobs FROM video_jobs WHERE status IN ('queued','running','cancel_requested');
SELECT count(*) AS accounts FROM accounts;
SELECT count(*) AS projects FROM projects;
SQL
runuser -u ai-video -- psql -X -v ON_ERROR_STOP=1 -d ai_video -c 'SELECT current_user; SELECT count(*) FROM accounts;'
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null
echo '=== HTTPS atual ==='
for path in /ready /api/auth/status /android-updates/experimental/manifest.json;do
 printf '%s ' "$path";curl -sS --max-time 8 -o /dev/null -w '%{http_code}\n' "https://137-131-243-114.sslip.io$path"
done
echo 'Diagnóstico concluído. Nenhum serviço ou banco alterado.'
