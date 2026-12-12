"""Private project storage. Browser rendering remains in the Vite studio."""
import json
import os
import secrets

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse

import psycopg
from psycopg.types.json import Jsonb

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
MAX_BODY = 512 * 1024

@app.middleware("http")
async def limit_body(request: Request, call_next):
    if request.method == "POST":
        size = 0
        chunks = []
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_BODY:
                return JSONResponse({"detail": "Requisição excede 512 KiB."}, 413)
            chunks.append(chunk)
        body = b"".join(chunks)

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        request = Request(request.scope, receive)
    return await call_next(request)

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

def connect():
    url = os.getenv("DATABASE_URL")
    if not url:
        raise HTTPException(503, "Banco ainda não configurado.")
    try:
        return psycopg.connect(url, sslmode="require", connect_timeout=4, options="-c statement_timeout=4000")
    except psycopg.Error:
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
