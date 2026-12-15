from typing import Literal
"""Private project storage. Browser rendering remains in the Vite studio."""
import json
import os
import secrets
import base64
import uuid
from jobs import Queue
from production import Request as ProductionRequest, Manifest, preserve_approved, Idea, Category, max_parts
from accounts import Accounts, Login, Register
from google_oidc import Google, Start, Link, Finish, Enrollment, Password, available
from ai_multi import Store, Orchestrator, Settings, Rating, AIError, MODELS, THEMES
from providers import catalog, validate_storyboard, InvalidStoryboard
from cinema_direction import DirectionBoard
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
RELEASE = 'cinema-production-v1'
TENANT_TABLES = ('projects','video_jobs','byok_provider_config','byok_calls','byok_cache','byok_ratings','production_series','production_ideas','job_events')
AUTH_TABLES = ('accounts','account_sessions','account_invites','auth_attempts','external_identities','oauth_transactions','oauth_enrollments')
def check_schema(db):
    db.execute('SELECT email,display_name FROM accounts LIMIT 0')
    db.execute('SELECT idempotency_key,request_fingerprint,attempt,resume_key FROM video_jobs LIMIT 0')
    role=db.execute('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user').fetchone()
    if not role or any(role):raise RuntimeError('Unsafe runtime database role')
    for table in TENANT_TABLES:
        row=db.execute('SELECT relrowsecurity,relforcerowsecurity,relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user) FROM pg_class WHERE oid=to_regclass(%s)',(table,)).fetchone()
        if row!=(True,True,False):raise RuntimeError('Unsafe tenant table configuration')
    for table in AUTH_TABLES+TENANT_TABLES:
        # SELECT is required; app's write paths and CI separately verify grants.
        row=db.execute("SELECT has_table_privilege(current_user,to_regclass(%s),'SELECT')",(table,)).fetchone()
        if not row or row!=(True,):raise RuntimeError('Candidate table unavailable')


@asynccontextmanager
async def lifespan(app):
    global pool, queue
    pool = ConnectionPool(os.environ["DATABASE_URL"], min_size=0, max_size=2,
        timeout=4, max_idle=60, num_workers=1, open=False,
        kwargs={"connect_timeout": 4, "options": "-c statement_timeout=4000"})
    pool.open()
    try:
        key=base64.b64decode(os.environ['BYOK_MASTER_KEY'],validate=True)
        if len(key)!=32:raise RuntimeError('BYOK master key invalid')
        with connect() as db:
            check_schema(db)
        from providers import ACTIVE
        queue = Queue(worker_connect, ACTIVE, tenant=tenant_connect, multi_factory=lambda uid:Orchestrator(store_for(uid)))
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

@app.middleware('http')
async def no_cache(request,call_next):
    if request.method=='POST' and request.url.path.startswith('/api/'):
        origin=request.headers.get('origin')
        local_redemption = (request.url.path == '/api/device-render/redeem' and
                            origin == 'https://137-131-243-114.sslip.io' and
                            os.environ.get('AVC_DEVICE_RENDER') == '1')
        if origin is not None and ((origin not in os.getenv('APP_ORIGINS','').split() and not local_redemption) or request.headers.get('content-type','').split(';')[0].strip().lower()!='application/json'):
            return JSONResponse({'detail':'Origem ou formato não autorizado.'},status_code=403,headers={'Cache-Control':'no-store'})
    response=await call_next(request)
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control']='no-store'
        response.headers['Pragma']='no-cache'
    return response

app.add_middleware(LimitBody)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("APP_ORIGINS", "").split(),
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
)

def account(authorization: str = Header(default="")):
    return Accounts(connect).authenticate(authorization)

@app.get("/api/auth/capabilities")
def auth_capabilities():return {"emailRegistration":True,"passwordRecovery":False}

@app.post("/api/auth/register",status_code=201)
def register(req:Register):
    return Accounts(connect).register(req)

@app.post("/api/auth/login")
def login(req:Login):
    return Accounts(connect).login(req)

@app.post("/api/auth/logout")
def logout(user=Depends(account)):
    Accounts(connect).logout(user)
    return {"ok":True}

@app.post("/api/auth/invite")
def invite(user=Depends(account)):
    return Accounts(connect).invite(user)

@contextmanager
def connect():
    if pool is None:
        raise HTTPException(503, "Banco ainda não configurado.")
    try:
        with pool.connection() as db:
            yield db
    except (PoolTimeout, psycopg.Error):
        raise HTTPException(503, "Banco indisponível.") from None

@contextmanager
def tenant_connect(uid):
    with connect() as db:
        db.execute("SELECT set_config('app.account_id',%s,true)",(str(uid),))
        yield db

@contextmanager
def worker_connect():
    with connect() as db:
        db.execute("SELECT set_config('app.worker','yes',true)")
        yield db

def store_for(uid):
    return Store(lambda:tenant_connect(uid),uid)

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
            check_schema(db)
    except (psycopg.Error,RuntimeError):
        raise HTTPException(503, "Banco indisponível ou migração pendente.") from None
    return {"status":"ready","release":RELEASE}

@app.get("/api/auth/status")
def status(user=Depends(account)):
    return {"accountId":str(user["id"]),"email":user.get("email"),"displayName":user.get("display_name"),"username":user['username'],"admin":user['admin'], "chatgpt": "disabled", "storyboardImport": True}

@app.get("/api/models")
def models(user=Depends(account)):
    return []

@app.post("/api/projects", status_code=201)
def create(project: Project,user=Depends(account)):
    board = project.storyboard
    try:
        validate_storyboard(board)
    except InvalidStoryboard as exc:
        raise HTTPException(422,str(exc)) from None
    with tenant_connect(user['id']) as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))",(str(user['id']),))
        if db.execute('SELECT count(*) FROM projects').fetchone()[0]>=200:raise HTTPException(429,'Limite de projetos.')
        row = db.execute(
            "INSERT INTO projects (account_id,title, storyboard) VALUES (%s,%s, %s) RETURNING id",
            (user['id'],project.title, Jsonb(board, dumps=lambda value: json.dumps(value, allow_nan=False))),
        ).fetchone()
    return {"id": row[0]}

@app.get("/api/projects")
def projects(before: int | None = None,user=Depends(account)):
    with tenant_connect(user['id']) as db:
        rows = db.execute(
            """SELECT p.id,p.title,p.created_at,
                 (SELECT j.id FROM video_jobs j WHERE j.account_id=p.account_id AND j.status='succeeded'
                   AND j.result->>'operation' IN ('episode','scene') AND j.result->'production'=p.storyboard
                  ORDER BY j.updated_at DESC LIMIT 1)
                 FROM projects p WHERE p.id < %s ORDER BY p.id DESC LIMIT 50""",
            (before if before is not None else 9223372036854775807,),
        ).fetchall()
    return [{"id": row[0], "title": row[1], "createdAt": row[2], **({"jobId":str(row[3])} if row[3] is not None else {})} for row in rows]

@app.get("/api/projects/{project_id}")
def project(project_id: int,user=Depends(account)):
    with tenant_connect(user['id']) as db:
        row = db.execute("SELECT id, title, storyboard FROM projects WHERE id = %s", (project_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Projeto não encontrado.")
    return dict(zip(("id", "title", "storyboard"), row))

# The library stores a copy of a completed, account-owned directed storyboard.
# Repeated save is idempotent for exact storyboard content; never accept a client-supplied board here.
@app.post("/api/jobs/{job_id}/project",status_code=201)
def save_directed_project(job_id: uuid.UUID,user=Depends(account)):
    uid=user["id"]
    with tenant_connect(uid) as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))",(str(uid),))
        row=db.execute("SELECT status,result FROM video_jobs WHERE account_id=%s AND id=%s",(uid,job_id)).fetchone()
        if row is None:raise HTTPException(404,"Produção não encontrada.")
        result=row[1] or {}
        if row[0]!="succeeded" or result.get("operation") not in ("episode","scene"):
            raise HTTPException(409,"Conclua o storyboard antes de salvar.")
        try:
            board=result["production"]
            title=DirectionBoard.model_validate(board).title.strip()
            if not 1<=len(title)<=160 or len(json.dumps(board,ensure_ascii=False,allow_nan=False).encode())>480*1024:
                raise ValueError("project bounds")
        except (ValueError,TypeError,KeyError):
            raise HTTPException(422,"Storyboard dirigido inválido.") from None
        existing=db.execute("SELECT id,title FROM projects WHERE account_id=%s AND storyboard=%s ORDER BY id DESC LIMIT 1",(uid,Jsonb(board))).fetchone()
        if existing:return {"id":existing[0],"title":existing[1]}
        if db.execute("SELECT count(*) FROM projects WHERE account_id=%s",(uid,)).fetchone()[0]>=200:
            raise HTTPException(429,"Limite de projetos.")
        saved=db.execute("INSERT INTO projects(account_id,title,storyboard) VALUES(%s,%s,%s) RETURNING id,title",(uid,title,Jsonb(board))).fetchone()
        return {"id":saved[0],"title":saved[1]}

class ProjectRename(BaseModel):
    title:str=Field(min_length=1,max_length=160)
    expectedTitle:str=Field(min_length=1,max_length=160)

class ProjectRemove(BaseModel):
    expectedTitle:str=Field(min_length=1,max_length=160)

@app.post("/api/projects/{project_id}/rename")
def rename_project(project_id:int,req:ProjectRename,user=Depends(account)):
    title=req.title.strip()
    if not title or any(ord(c)<32 for c in title):raise HTTPException(422,"Nome inválido.")
    uid=user["id"]
    with tenant_connect(uid) as db:
        row=db.execute("SELECT title FROM projects WHERE account_id=%s AND id=%s FOR UPDATE",(uid,project_id)).fetchone()
        if row is None:raise HTTPException(404,"Projeto não encontrado.")
        if row[0]==title:return {"id":project_id,"title":title}
        if row[0]!=req.expectedTitle:raise HTTPException(409,"Projeto alterado em outra sessão.")
        db.execute("UPDATE projects SET title=%s WHERE account_id=%s AND id=%s",(title,uid,project_id))
    return {"id":project_id,"title":title}

@app.post("/api/projects/{project_id}/remove")
def remove_saved_project(project_id:int,req:ProjectRemove,user=Depends(account)):
    uid=user["id"]
    with tenant_connect(uid) as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))",(str(uid),))
        row=db.execute("SELECT title,storyboard FROM projects WHERE account_id=%s AND id=%s FOR UPDATE",(uid,project_id)).fetchone()
        if row is None:raise HTTPException(404,"Projeto não encontrado.")
        if row[0]!=req.expectedTitle:raise HTTPException(409,"Projeto alterado em outra sessão.")
        source=db.execute("""SELECT 1 FROM video_jobs WHERE account_id=%s AND status='succeeded'
            AND result->>'operation' IN ('episode','scene') AND result->'production'=%s LIMIT 1""",(uid,Jsonb(row[1]))).fetchone()
        if not source:raise HTTPException(409,"Projeto sem produção recuperável; preservado.")
        db.execute("DELETE FROM projects WHERE account_id=%s AND id=%s",(uid,project_id))
    return {"removed":True}


class JobRequest(BaseModel):
    provider: str = Field(min_length=1,max_length=40)
    model: str | None = Field(default=None,max_length=120)
    storyboard: dict | None = None
    mode: str = Field(default="economy",max_length=16)
    theme: str = Field(default="",max_length=90)
    duration: int = Field(default=75,ge=45,le=90)
    target: str | None = Field(default=None,max_length=40)
    contract: Literal["directed-beats-v1","cinema-v2"] = "directed-beats-v1"
    benchmark: int = Field(default=0,ge=0,le=2)

@app.get("/api/providers")
def providers(user=Depends(account)):
    return catalog()

def queue_error(e):
    return HTTPException(409 if e.code in ("idempotency_conflict","job_not_resumable","resume_limit") else 429,e.code)

@app.post("/api/jobs",status_code=202)
def create_job(job: JobRequest,user=Depends(account),idempotency_key:uuid.UUID|None=Header(default=None)):
    if queue is None:raise HTTPException(503,"Fila indisponível.")
    if job.provider == "multi":
        if job.mode not in ("economy","quality","auto","benchmark","test") or (job.mode not in ("benchmark","test") and len(job.theme.strip())<3):
            raise HTTPException(422,"Modo ou tema inválido.")
        if job.mode=="test" and job.model not in MODELS.get(job.target,()):raise HTTPException(422,"Modelo inválido.")
        req={"mode":job.mode,"theme":THEMES[job.benchmark] if job.mode in ("test","benchmark") else job.theme.strip(),"duration":job.duration,"target":job.target,"model":job.model,"contract":job.contract}
        try:return queue.create(user['id'],'multi',None,req,idempotency_key)
        except AIError as e:raise queue_error(e) from None
    if job.provider != "assisted":
        raise HTTPException(503,"Geração remota desabilitada. Importe um storyboard.")
    if job.model is not None or job.storyboard is None:
        raise HTTPException(422,"Validação assistida exige storyboard e não usa modelo.")
    if queue is None:
        raise HTTPException(503,"Fila indisponível.")
    try:return queue.create(user["id"],"assisted",None,{"storyboard":job.storyboard},idempotency_key)
    except AIError as e:raise queue_error(e) from None

@app.get("/api/jobs")
def list_jobs(user=Depends(account)):
    return queue.list(user['id'])

@app.get("/api/jobs/events")
def job_events(after:int=0,user=Depends(account)):
    if not 0<=after<=9223372036854775807:raise HTTPException(422,"Cursor inválido.")
    return queue.events(user["id"],after)

@app.get("/api/jobs/by-idempotency/{key}")
def recover_job(key: uuid.UUID, user=Depends(account)):
    if queue is None:
        raise HTTPException(503,"Fila indisponível.")
    result=queue.by_idempotency_key(user["id"],key)
    # A miss is only an observation; a concurrent POST may still commit.
    if result is None:
        raise HTTPException(404,"Tarefa não encontrada.")
    return result

@app.get("/api/jobs/{job_id}")
def get_job(job_id: uuid.UUID,user=Depends(account)):
    result=queue.get(user['id'],job_id)
    if result is None:
        raise HTTPException(404,"Tarefa não encontrada.")
    return result

@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: uuid.UUID,user=Depends(account)):
    result=queue.cancel(user['id'],job_id)
    if result is None:
        raise HTTPException(404,"Tarefa não encontrada.")
    return result

@app.post("/api/jobs/{job_id}/resume",status_code=202)
def resume_job(job_id:uuid.UUID,user=Depends(account),idempotency_key:uuid.UUID=Header()):
    try:result=queue.resume(user["id"],job_id,idempotency_key)
    except AIError as e:raise queue_error(e) from None
    if result is None:raise HTTPException(404,"Tarefa não encontrada.")
    return result

@app.get("/api/ai/providers")
def ai_status(user=Depends(account)):
    return store_for(user['id']).status()

@app.post("/api/ai/providers/{provider}")
def ai_config(provider:str,settings:Settings,user=Depends(account)):
    try:store_for(user['id']).config(provider,settings)
    except AIError as e:raise HTTPException(422,e.code) from None
    return {"ok":True}

@app.post("/api/ai/providers/{provider}/remove")
def ai_remove(provider:str,user=Depends(account)):
    store_for(user['id']).delete(provider)
    return {"ok":True}

@app.get("/api/ai/benchmarks")
def ai_benchmarks(user=Depends(account)):
    return {"themes":THEMES}

@app.post("/api/ai/benchmarks/{job_id}/rating")
def ai_rating(job_id:uuid.UUID,rating:Rating,user=Depends(account)):
    job=queue.get(user['id'],job_id)
    if not job or job["status"]!="succeeded" or job["result"].get("mode")!="benchmark":
        raise HTTPException(422,"Benchmark inválido.")
    if not any(x["valid"] and (x["provider"],x["model"])==(rating.provider,rating.model) for x in job["result"]["results"]):
        raise HTTPException(422,"Modelo não avaliado.")
    with tenant_connect(user['id']) as db:
        db.execute("""INSERT INTO byok_ratings(job_id,provider,model,narrative,coherence,creativity) VALUES(%s,%s,%s,%s,%s,%s)
        ON CONFLICT(account_id,job_id,provider,model) DO UPDATE SET narrative=excluded.narrative,coherence=excluded.coherence,creativity=excluded.creativity""",
        (job_id,rating.provider,rating.model,rating.narrative,rating.coherence,rating.creativity))
    return {"ok":True}

@app.get("/api/ai/usage")
def ai_usage(user=Depends(account)):
    return store_for(user['id']).history()


@contextmanager
def production_tenant(uid):
    with tenant_connect(uid) as db:
        for table in ('production_series','production_ideas'):
            row=db.execute("SELECT relrowsecurity,relforcerowsecurity,relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user) FROM pg_class WHERE oid=to_regclass(%s)",(table,)).fetchone()
            if row!=(True,True,False):raise HTTPException(503,"Produção experimental indisponível; migração segura pendente.")
        yield db

class SeriesWrite(BaseModel):
    manifest:Manifest
    revision:int=Field(default=0,ge=0)
from render_api import available as render_available, make_router as render_router
app.include_router(render_router(account, lambda uid, ident: queue.get(uid, ident) if queue else None))
from device_render import make_router as device_router, enabled as device_render_enabled
def live_session(uid, session):
    with connect() as db:
        return bool(db.execute("SELECT 1 FROM account_sessions WHERE account_id=%s AND token_hash=%s AND expires_at>now()", (uid,session)).fetchone())
app.include_router(device_router(account, lambda uid, ident: queue.get(uid, ident) if queue else None, live_session))

@app.get("/api/remote-owner/readiness")
def remote_owner_readiness():
    # No credentials, account IDs, or infrastructure addresses in this public check.
    # Only the operator may enable the isolated Android candidate.
    if os.environ.get("AVC_REMOTE_OWNER_ENABLED")!="1" or not os.environ.get("AVC_REMOTE_ACCOUNT"):
        raise HTTPException(503,"remote_owner_disabled")
    return {"contract":"avc-remote-owner-v1","enabled":True}

@app.get("/api/production/capabilities")
def production_capabilities(user=Depends(account)):
    with production_tenant(user["id"]):pass
    return {"contract":RELEASE,"maxParts":max_parts(),"targets":["auto","groq","openrouter","cerebras"],"budgetUsd":0,"projectLibrary":True,"taskRecovery":{"idempotency":True,"idempotencyLookup":True,"renderPhases":True,"explicitResume":True,"events":True,"maxAttempts":2,"checkpoint":"production-operation","remoteStages":["script","direction"],"voice":render_available(str(user["id"])),"render":render_available(str(user["id"])),"deviceRender":device_render_enabled()}}

@app.post("/api/production/jobs",status_code=202)
def production_job(req:ProductionRequest,user=Depends(account),idempotency_key:uuid.UUID|None=Header(default=None)):
    if queue is None:raise HTTPException(503,"Fila indisponível.")
    original={"production":req.model_dump(exclude_none=True)}
    # Titles are read through the tenant policy; no other account history.
    with production_tenant(user["id"]) as db:
        if req.operation=="idea":
            titles=[r[0] for r in db.execute("SELECT title FROM projects ORDER BY id DESC LIMIT 20").fetchall()]
            titles += [r[0] for r in db.execute("SELECT manifest->'outline'->>'title' FROM production_series ORDER BY updated_at DESC LIMIT 20").fetchall()]
            titles += [r[0] for r in db.execute("SELECT idea->>'title' FROM production_ideas ORDER BY created_at DESC LIMIT 20").fetchall()]
            req.history=list(dict.fromkeys(req.history+titles))[:20]
    try:return queue.create(user["id"],"multi",None,{"production":req.model_dump(exclude_none=True)},idempotency_key,original)
    except AIError as e:raise queue_error(e) from None

@app.get("/api/production/series")
def list_series(user=Depends(account)):
    with production_tenant(user["id"]) as db:
        rows=db.execute("SELECT id,revision,manifest->'outline'->>'title',updated_at FROM production_series ORDER BY updated_at DESC LIMIT 50").fetchall()
    return [dict(zip(("id","revision","title","updatedAt"),r)) for r in rows]

@app.get("/api/production/series/{ident}")
def read_series(ident:uuid.UUID,user=Depends(account)):
    with production_tenant(user["id"]) as db:
        row=db.execute("SELECT id,revision,manifest FROM production_series WHERE id=%s",(ident,)).fetchone()
    if row is None:raise HTTPException(404,"Série não encontrada.")
    return dict(zip(("id","revision","manifest"),row))

@app.post("/api/production/series",status_code=201)
def create_series(req:SeriesWrite,user=Depends(account)):
    if req.revision!=0:raise HTTPException(409,"Revisão inválida.")
    if len(req.manifest.episodes)>max_parts():raise HTTPException(422,"Limite de episódios da instalação.")
    ident=uuid.uuid4()
    with production_tenant(user["id"]) as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,2))",(str(user["id"]),))
        if db.execute("SELECT count(*) FROM production_series").fetchone()[0]>=100:raise HTTPException(429,"Limite de séries.")
        db.execute("INSERT INTO production_series(id,manifest) VALUES(%s,%s)",(ident,Jsonb(req.manifest.model_dump(exclude_none=True))))
    return {"id":ident,"revision":1,"manifest":req.manifest.model_dump(exclude_none=True)}

@app.post("/api/production/series/{ident}")
def update_series(ident:uuid.UUID,req:SeriesWrite,user=Depends(account)):
    with production_tenant(user["id"]) as db:
        row=db.execute("SELECT revision,manifest FROM production_series WHERE id=%s FOR UPDATE",(ident,)).fetchone()
        if row is None:raise HTTPException(404,"Série não encontrada.")
        if row[0]!=req.revision:raise HTTPException(409,"Série alterada em outra sessão. Reabra antes de salvar.")
        try:preserve_approved(Manifest.model_validate(row[1]),req.manifest)
        except ValueError:raise HTTPException(409,"Episódios aprovados e identidades canônicas estão bloqueados.") from None
        revision=row[0]+1
        db.execute("UPDATE production_series SET revision=%s,manifest=%s,updated_at=now() WHERE id=%s",(revision,Jsonb(req.manifest.model_dump(exclude_none=True)),ident))
    return {"id":ident,"revision":revision,"manifest":req.manifest.model_dump(exclude_none=True)}

class IdeaWrite(BaseModel):
    category:Category
    idea:Idea
@app.post("/api/production/ideas",status_code=201)
def create_idea(req:IdeaWrite,user=Depends(account)):
    ident=uuid.uuid4()
    with production_tenant(user["id"]) as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,3))",(str(user["id"]),))
        if db.execute("SELECT count(*) FROM production_ideas").fetchone()[0]>=100:raise HTTPException(429,"Limite de ideias.")
        db.execute("INSERT INTO production_ideas(id,category,idea) VALUES(%s,%s,%s)",(ident,req.category,Jsonb(req.idea.model_dump())))
    return {"id":ident,"category":req.category,"idea":req.idea.model_dump()}
@app.get("/api/production/ideas")
def list_ideas(user=Depends(account)):
    with production_tenant(user["id"]) as db:
        rows=db.execute("SELECT id,category,idea,created_at FROM production_ideas ORDER BY created_at DESC LIMIT 50").fetchall()
    return [dict(zip(("id","category","idea","createdAt"),r)) for r in rows]

@app.get("/api/auth/google/status")
def google_status():return {"enabled":available()}

@app.post("/api/auth/google/start")
def google_start(req:Start):return Google(connect).start(req)

@app.post("/api/auth/google/link")
def google_link(req:Link,user=Depends(account)):return Google(connect).start(req,user)

@app.post("/api/auth/google/finish")
def google_finish(req:Finish):return Google(connect).finish(req)

@app.post("/api/auth/google/enroll",status_code=201)
def google_enroll(req:Enrollment):return Google(connect).enroll(req)

@app.get("/api/auth/google/profile")
def google_profile(user=Depends(account)):return Google(connect).profile(user)

@app.post("/api/auth/google/unlink")
def google_unlink(req:Password,user=Depends(account)):return Google(connect).unlink(user,req)
