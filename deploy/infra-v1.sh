#!/bin/bash
# Fixed, digest-authorized infrastructure operation.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C DEBIAN_FRONTEND=noninteractive
umask 022
[[ $EUID -eq 0 && $# -eq 0 ]] || exit 1
exec 9>/run/lock/ai-video-ops.lock
flock -n 9
domain=137-131-243-114.sslip.io
base=/opt/ai-video-creator
appdir=$base/current
envfile=/etc/ai-video-creator.env
marker=$base/.infra-v1
echo '=== PRECHECK ==='
. /etc/os-release
[[ "$ID" == ubuntu && "$VERSION_ID" == 22.04 ]]
[[ $(swapon --bytes --noheadings --show=SIZE | awk '{s+=$1} END {printf "%.0f",s}') -ge 2146435072 ]]
[[ $(df -B1 --output=avail / | tail -1) -ge 5368709120 ]]
for svc in nginx apache2; do
  if systemctl is-active --quiet "$svc"; then echo "Proxy conflitante: $svc"; exit 1; fi
done
if [[ ! -f "$marker" ]]; then
  for p in "$base" "$envfile" /etc/systemd/system/ai-video-creator.service; do
    [[ ! -e "$p" && ! -L "$p" ]] || { echo "Objeto existente: $p"; exit 1; }
  done
  ! id ai-video >/dev/null 2>&1 || { echo 'Usuario ai-video ja existe'; exit 1; }
  if systemctl is-active --quiet caddy || systemctl is-active --quiet postgresql; then
    echo 'Proxy ou banco preexistente; revisar'; exit 1
  fi
  install -d -o root -g root -m 0755 "$base" "$appdir"
  touch "$marker"
fi
echo '=== APT ==='
apt-get -o DPkg::Lock::Timeout=180 update -qq
apt-get -o DPkg::Lock::Timeout=180 install -y -qq --no-install-recommends postgresql python3 python3-venv curl ca-certificates gnupg debian-keyring debian-archive-keyring apt-transport-https
echo '=== POSTGRESQL ==='
[[ $(pg_lsclusters --no-header | awk '{print $1 "/" $2}') == 14/main ]] || { echo 'Cluster inesperado'; exit 1; }
install -d -m 0755 /etc/postgresql/14/main/conf.d
cat > /etc/postgresql/14/main/conf.d/99-ai-video.conf <<'PGCONF'
listen_addresses = ''
shared_buffers = 64MB
effective_cache_size = 256MB
work_mem = 2MB
maintenance_work_mem = 32MB
max_connections = 15
PGCONF
systemctl enable --now postgresql
systemctl restart postgresql@14-main
pg_isready -q
if ! id ai-video >/dev/null 2>&1; then
  useradd --system --home-dir "$base" --no-create-home --shell /usr/sbin/nologin ai-video
fi
runuser -u postgres -- psql -X -v ON_ERROR_STOP=1 -d postgres <<'SQL'
SELECT 'CREATE ROLE "ai-video" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='ai-video') \gexec
ALTER ROLE "ai-video" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD NULL;
SELECT 'CREATE DATABASE ai_video OWNER postgres' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname='ai_video') \gexec
REVOKE ALL ON DATABASE ai_video FROM PUBLIC;
GRANT CONNECT ON DATABASE ai_video TO "ai-video";
SQL
runuser -u postgres -- psql -X -v ON_ERROR_STOP=1 -d ai_video <<'MIGRATION'
BEGIN;
CREATE TABLE IF NOT EXISTS projects (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title VARCHAR(160) NOT NULL,
    storyboard JSONB NOT NULL CHECK (jsonb_typeof(storyboard) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
COMMIT;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO "ai-video";
GRANT SELECT, INSERT ON public.projects TO "ai-video";
GRANT USAGE ON SEQUENCE public.projects_id_seq TO "ai-video";
MIGRATION
runuser -u ai-video -- psql -X -v ON_ERROR_STOP=1 -d ai_video -c 'SELECT count(*) FROM projects;'
runuser -u postgres -- psql -X -d postgres -c "SELECT name,setting,unit FROM pg_settings WHERE name IN ('listen_addresses','shared_buffers','effective_cache_size','work_mem','maintenance_work_mem','max_connections') ORDER BY name;"
echo '=== PYTHON / APP ==='
cat > "$appdir/app.py" <<'APP'
"""Private project storage. Browser rendering remains in the Vite studio."""
import json
import os
import secrets
from contextlib import asynccontextmanager, contextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool, PoolTimeout

pool = None

@asynccontextmanager
async def lifespan(app):
    global pool
    pool = ConnectionPool(os.environ["DATABASE_URL"], min_size=0, max_size=2,
        timeout=4, max_idle=60, num_workers=1, open=False,
        kwargs={"connect_timeout": 4, "options": "-c statement_timeout=4000"})
    pool.open()
    try:
        yield
    finally:
        pool.close()

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
MAX_BODY = 512 * 1024

class LimitBody:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        body = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            body.extend(event.get("body", b""))
            if len(body) > MAX_BODY:
                return await JSONResponse({"detail": "Requisição excede 512 KiB."}, 413)(scope, receive, send)
            if not event.get("more_body", False):
                break
        sent = False
        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()
        return await self.app(scope, replay, send)

app.add_middleware(LimitBody)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("APP_ORIGINS", "").split(),
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)

def owner(authorization: str = Header(default="")):
    secret = os.getenv("OWNER_TOKEN", "")
    if len(secret) < 32:
        raise HTTPException(503, "Acesso privado ainda não configurado.")
    if not secrets.compare_digest(authorization.encode(), f"Bearer {secret}".encode()):
        raise HTTPException(401, "Autenticação necessária.")

@contextmanager
def connect():
    if pool is None:
        raise HTTPException(503, "Banco ainda não configurado.")
    try:
        with pool.connection() as db:
            yield db
    except (PoolTimeout, psycopg.Error):
        raise HTTPException(503, "Banco indisponível.") from None

class Project(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    storyboard: dict

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/ready")
def ready():
    try:
        with connect() as db:
            db.execute("SELECT id FROM projects LIMIT 0")
    except psycopg.Error:
        raise HTTPException(503, "Banco indisponível ou migração pendente.") from None
    return {"status": "ready"}

@app.get("/api/auth/status", dependencies=[Depends(owner)])
def status():
    return {"owner": True, "chatgpt": "disabled", "storyboardImport": True}

@app.get("/api/models", dependencies=[Depends(owner)])
def models():
    return []

@app.post("/api/projects", status_code=201, dependencies=[Depends(owner)])
def create(project: Project):
    board = project.storyboard
    scenes = board.get("scenes")
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= 60 or any(
        not isinstance(scene, dict) for scene in scenes
    ):
        raise HTTPException(422, "O storyboard deve conter de 1 a 60 cenas.")
    with connect() as db:
        row = db.execute(
            "INSERT INTO projects (title, storyboard) VALUES (%s, %s) RETURNING id",
            (project.title, Jsonb(board, dumps=lambda value: json.dumps(value, allow_nan=False))),
        ).fetchone()
    return {"id": row[0]}

@app.get("/api/projects", dependencies=[Depends(owner)])
def projects(before: int | None = None):
    with connect() as db:
        rows = db.execute(
            "SELECT id, title, created_at FROM projects WHERE id < %s ORDER BY id DESC LIMIT 50",
            (before if before is not None else 9223372036854775807,),
        ).fetchall()
    return [{"id": row[0], "title": row[1], "createdAt": row[2]} for row in rows]

@app.get("/api/projects/{project_id}", dependencies=[Depends(owner)])
def project(project_id: int):
    with connect() as db:
        row = db.execute("SELECT id, title, storyboard FROM projects WHERE id = %s", (project_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Projeto não encontrado.")
    return dict(zip(("id", "title", "storyboard"), row))

@app.post("/api/jobs", dependencies=[Depends(owner)])
def create_job():
    raise HTTPException(503, "Geração remota desabilitada. Importe um storyboard.")
APP
cat > "$appdir/requirements.txt" <<'REQ'
fastapi>=0.115,<1
psycopg[binary,pool]>=3.2,<4
uvicorn>=0.30,<1
REQ
if [[ ! -d "$appdir/.venv" ]]; then
  install -d -o ai-video -g ai-video -m 0755 "$appdir/.venv"
  runuser -u ai-video -- python3 -m venv "$appdir/.venv"
fi
runuser -u ai-video -- "$appdir/.venv/bin/python" -m pip --disable-pip-version-check install --no-cache-dir --only-binary=:all: -q -r "$appdir/requirements.txt"
runuser -u ai-video -- "$appdir/.venv/bin/python" -m pip check
runuser -u ai-video -- "$appdir/.venv/bin/python" -m pip freeze
if [[ ! -f "$envfile" ]]; then
  (umask 077; printf 'DATABASE_URL=postgresql:///ai_video?user=ai-video&host=/var/run/postgresql&sslmode=disable\nOWNER_TOKEN=%s\nAPP_ORIGINS=https://ai-video-creator-pearl.vercel.app\n' "$(python3 -c 'import secrets; print(secrets.token_hex(32))')" > "$envfile")
fi
chown root:root "$envfile"
chmod 0600 "$envfile"
cat > /etc/systemd/system/ai-video-creator.service <<'UNIT'
[Unit]
Description=AI Video Creator API
After=network-online.target postgresql.service
Requires=postgresql.service
Wants=network-online.target

[Service]
User=ai-video
Group=ai-video
WorkingDirectory=/opt/ai-video-creator/current
EnvironmentFile=/etc/ai-video-creator.env
ExecStart=/opt/ai-video-creator/current/.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8091 --workers 1 --limit-concurrency 16 --timeout-keep-alive 5
Restart=on-failure
RestartSec=5
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
MemoryMax=256M
MemoryAccounting=yes
CPUAccounting=yes
UMask=0077

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable ai-video-creator
systemctl restart ai-video-creator
for i in $(seq 1 30); do
  if curl -fsS --max-time 2 http://127.0.0.1:8091/ready >/dev/null 2>&1; then break; fi
  sleep 1
done
curl -fsS --max-time 5 http://127.0.0.1:8091/health; echo
curl -fsS --max-time 5 http://127.0.0.1:8091/ready; echo
echo '=== AUTH / PERSISTENCE ==='
python3 - <<'TEST'
import json, urllib.request, urllib.error, subprocess, time, uuid
base="http://127.0.0.1:8091"
env=dict(line.rstrip("\n").split("=",1) for line in open("/etc/ai-video-creator.env") if "=" in line)
def request(path, token=None, body=None, origin=None):
    headers={}
    if token: headers["Authorization"]="Bearer "+token
    if body is not None: headers["Content-Type"]="application/json"
    if origin: headers["Origin"]=origin
    req=urllib.request.Request(base+path, headers=headers, data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req,timeout=8) as r: return r.status,json.load(r),r.headers
    except urllib.error.HTTPError as e: return e.code,{},e.headers
assert request("/api/projects")[0]==401
assert request("/api/projects","invalid")[0]==401
token=env["OWNER_TOKEN"]
assert request("/api/auth/status",token)[1]["chatgpt"]=="disabled"
assert request("/api/jobs",token,{})[0]==503
origin="https://ai-video-creator-pearl.vercel.app"
assert request("/api/projects",token,origin=origin)[2]["Access-Control-Allow-Origin"]==origin
assert request("/api/projects",token,origin="https://invalid.example")[2].get("Access-Control-Allow-Origin") is None
title="__infra_smoke_"+uuid.uuid4().hex
board={"scenes":[{"narration":"infra smoke test"}]}
status,payload,_=request("/api/projects",token,{"title":title,"storyboard":board})
assert status==201
pid=int(payload["id"])
try:
    subprocess.run(["systemctl","restart","ai-video-creator"],check=True)
    for _ in range(30):
        try:
            status,data,_=request("/api/projects/"+str(pid),token)
            if status==200:
                assert data["storyboard"]==board and data["title"]==title
                break
        except OSError: pass
        time.sleep(1)
    else: raise RuntimeError("persistencia falhou")
    print("PASS: auth 401, owner auth, Codex disabled, CORS exact, create/read after restart")
finally:
    subprocess.run(["runuser","-u","postgres","--","psql","-X","-v","ON_ERROR_STOP=1","-d","ai_video","-c","DELETE FROM projects WHERE id="+str(pid)+" AND title='"+title+"'"],check=True)
TEST
echo '=== BACKUP LOCAL ==='
install -d -o root -g root -m 0700 "$base/backups"
(umask 077; runuser -u postgres -- pg_dump -Fc ai_video > "$base/backups/initial.dump.tmp")
mv -f "$base/backups/initial.dump.tmp" "$base/backups/initial.dump"
pg_restore -l "$base/backups/initial.dump" >/dev/null
echo 'Backup criado; restauracao integral ainda nao testada.'
echo '=== CADDY ==='
if [[ ! -f /usr/share/keyrings/caddy-stable-archive-keyring.gpg ]]; then
  curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --batch --yes --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  chmod 0644 /usr/share/keyrings/caddy-stable-archive-keyring.gpg
fi
curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
chmod 0644 /etc/apt/sources.list.d/caddy-stable.list
apt-get -o DPkg::Lock::Timeout=180 update -qq
apt-get -o DPkg::Lock::Timeout=180 install -y -qq caddy
install -d -o caddy -g caddy -m 0750 /var/log/caddy
cat > /etc/caddy/Caddyfile.ai-video-candidate <<'CADDY'
137-131-243-114.sslip.io {
    encode gzip
    header {
        X-Content-Type-Options nosniff
        Referrer-Policy no-referrer
        Strict-Transport-Security "max-age=86400"
        -Server
    }
    log {
        output file /var/log/caddy/ai-video-access.log {
            roll_size 10MiB
            roll_keep 3
            roll_keep_for 168h
        }
    }
    @api path /api/* /health /ready
    handle @api {
        reverse_proxy 127.0.0.1:8091
    }
    handle {
        respond 404
    }
}
CADDY
runuser -u caddy -- caddy validate --config /etc/caddy/Caddyfile.ai-video-candidate --adapter caddyfile
if [[ ! -f /etc/caddy/Caddyfile.ai-video-original ]]; then cp -p /etc/caddy/Caddyfile /etc/caddy/Caddyfile.ai-video-original; fi
install -m 0644 /etc/caddy/Caddyfile.ai-video-candidate /etc/caddy/Caddyfile
systemctl enable --now caddy
systemctl reload caddy
echo '=== FIREWALL ==='
if command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then
  ufw allow 80/tcp
  ufw allow 443/tcp
elif command -v iptables >/dev/null; then
  for port in 80 443; do
    iptables -C INPUT -p tcp --dport "$port" -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -p tcp --dport "$port" -j ACCEPT
  done
  if command -v netfilter-persistent >/dev/null; then netfilter-persistent save; else echo 'Host firewall persistence pending'; fi
fi
getent ahostsv4 "$domain" | head -n 3 || true
echo '=== RESOURCE MEASUREMENT ==='
free -h
swapon --show
for service in ai-video-creator postgresql@14-main caddy; do
  systemctl is-active "$service"
  systemctl show "$service" -p MemoryCurrent -p CPUUsageNSec -p TasksCurrent
done
vmstat 1 4
ss -lnt | grep -E '(:80 |:443 |:8091 |:5432 )' || true
echo 'INFRA_LOCAL_OK; external HTTPS still requires public verification'
