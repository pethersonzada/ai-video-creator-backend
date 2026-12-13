"""Private project storage. Browser rendering remains in the Vite studio."""
import json
import os
import secrets
import uuid
from jobs import Queue
from ai_multi import Store, Orchestrator, Settings, Rating, AIError, MODELS, THEMES
from providers import catalog, validate_storyboard, InvalidStoryboard
from contextlib import asynccontextmanager, contextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool, PoolTimeout

pool = None
queue = None

@asynccontextmanager
async def lifespan(app):
    global pool, queue
    pool = ConnectionPool(os.environ["DATABASE_URL"], min_size=0, max_size=2,
        timeout=4, max_idle=60, num_workers=1, open=False,
        kwargs={"connect_timeout": 4, "options": "-c statement_timeout=4000"})
    pool.open()
    try:
        store = Store(connect)
        from providers import ACTIVE
        queue = Queue(connect, {**ACTIVE, 'multi':Orchestrator(store)})
        queue.start()
        yield
    finally:
        if queue is not None:
            queue.close()
        pool.close()

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
@app.exception_handler(RequestValidationError)
async def safe_validation(request, exc):
    return JSONResponse({'detail':'Dados inválidos.'},status_code=422)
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
            db.execute("SELECT id FROM video_jobs LIMIT 0")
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
    try:
        validate_storyboard(board)
    except InvalidStoryboard as exc:
        raise HTTPException(422,str(exc)) from None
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


class JobRequest(BaseModel):
    provider: str = Field(min_length=1,max_length=40)
    model: str | None = Field(default=None,max_length=120)
    storyboard: dict | None = None
    mode: str = Field(default="economy",max_length=16)
    theme: str = Field(default="",max_length=90)
    duration: int = Field(default=75,ge=45,le=90)
    target: str | None = Field(default=None,max_length=40)
    benchmark: int = Field(default=0,ge=0,le=2)

@app.get("/api/providers", dependencies=[Depends(owner)])
def providers():
    return catalog()

@app.post("/api/jobs",status_code=202,dependencies=[Depends(owner)])
def create_job(job: JobRequest):
    if job.provider == "multi":
        if job.mode not in ("economy","quality","auto","benchmark","test") or (job.mode not in ("benchmark","test") and len(job.theme.strip())<3):
            raise HTTPException(422,"Modo ou tema inválido.")
        if job.mode=="test" and job.model not in MODELS.get(job.target,()):raise HTTPException(422,"Modelo inválido.")
        req={"mode":job.mode,"theme":THEMES[job.benchmark] if job.mode in ("test","benchmark") else job.theme.strip(),"duration":job.duration,"target":job.target,"model":job.model}
        try:return queue.create('multi',None,req)
        except AIError as e:raise HTTPException(429,e.code) from None
    if job.provider != "assisted":
        raise HTTPException(503,"Geração remota desabilitada. Importe um storyboard.")
    if job.model is not None or job.storyboard is None:
        raise HTTPException(422,"Validação assistida exige storyboard e não usa modelo.")
    if queue is None:
        raise HTTPException(503,"Fila indisponível.")
    try:return queue.create("assisted",None,{"storyboard":job.storyboard})
    except AIError as e:raise HTTPException(429,e.code) from None

@app.get("/api/jobs",dependencies=[Depends(owner)])
def list_jobs():
    return queue.list()

@app.get("/api/jobs/{job_id}",dependencies=[Depends(owner)])
def get_job(job_id: uuid.UUID):
    result=queue.get(job_id)
    if result is None:
        raise HTTPException(404,"Tarefa não encontrada.")
    return result

@app.post("/api/jobs/{job_id}/cancel",dependencies=[Depends(owner)])
def cancel_job(job_id: uuid.UUID):
    result=queue.cancel(job_id)
    if result is None:
        raise HTTPException(404,"Tarefa não encontrada.")
    return result

@app.get("/api/ai/providers",dependencies=[Depends(owner)])
def ai_status():
    return Store(connect).status()

@app.post("/api/ai/providers/{provider}",dependencies=[Depends(owner)])
def ai_config(provider:str,settings:Settings):
    try:Store(connect).config(provider,settings)
    except AIError as e:raise HTTPException(422,e.code) from None
    return {"ok":True}

@app.post("/api/ai/providers/{provider}/remove",dependencies=[Depends(owner)])
def ai_remove(provider:str):
    Store(connect).delete(provider)
    return {"ok":True}

@app.get("/api/ai/benchmarks",dependencies=[Depends(owner)])
def ai_benchmarks():
    return {"themes":THEMES}

@app.post("/api/ai/benchmarks/{job_id}/rating",dependencies=[Depends(owner)])
def ai_rating(job_id:uuid.UUID,rating:Rating):
    job=queue.get(job_id)
    if not job or job["status"]!="succeeded" or job["result"].get("mode")!="benchmark":
        raise HTTPException(422,"Benchmark inválido.")
    if not any(x["valid"] and (x["provider"],x["model"])==(rating.provider,rating.model) for x in job["result"]["results"]):
        raise HTTPException(422,"Modelo não avaliado.")
    with connect() as db:
        db.execute("""INSERT INTO ai_ratings(job_id,provider,model,narrative,coherence,creativity) VALUES(%s,%s,%s,%s,%s,%s)
        ON CONFLICT(job_id,provider,model) DO UPDATE SET narrative=excluded.narrative,coherence=excluded.coherence,creativity=excluded.creativity""",
        (job_id,rating.provider,rating.model,rating.narrative,rating.coherence,rating.creativity))
    return {"ok":True}
