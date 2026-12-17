"""A single persistent worker. No provider keys, arbitrary commands or server rendering."""
import hashlib
import json
import logging
import threading
import time
import uuid
from psycopg.types.json import Jsonb
from providers import ACTIVE, Cancelled, InvalidStoryboard
from ai_multi import AIError

log = logging.getLogger("ai_video.jobs")
FIELDS = "id,provider,model,status,error_code,created_at,updated_at,CASE WHEN request->\'production\'->>\'operation\' IN (\'idea\',\'outline\',\'episode\',\'scene\') THEN request->\'production\'->>\'operation\' ELSE \'storyboard\' END,attempt"
def snapshot(row):
    return dict(zip(("id","provider","model","status","errorCode","createdAt","updatedAt","stage","attempt"),row))

# Return only user-owned production fields needed to reopen direction editing.
# Never expose stored provider configuration, transport headers or arbitrary request data.
TITLE = "COALESCE(NULLIF(result->'production'->>'title',''),NULLIF(left(request->'production'->>'theme',90),''),NULLIF(result->>'title',''))"
def direction_context(request):
    raw = request.get("production") if isinstance(request,dict) else None
    if not isinstance(raw,dict) or raw.get("operation") not in ("episode","scene"):
        return None
    from production import Request
    try:
        validated = Request.model_validate(raw)
    except (ValueError, TypeError):
        return None
    allowed = {"category","theme","duration","parts","target","narrator","world","genre","outline","episode"}
    return validated.model_dump(mode="json",include=allowed,exclude_none=True)

class Queue:
    def __init__(self, connect, providers=None, tenant=None, multi_factory=None):
        self.connect = connect
        self.tenant = tenant
        self.multi_factory = multi_factory
        self.providers = ACTIVE if providers is None else providers
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        self.watchdog = None

    def start(self):
        # A crash cannot be mistaken for success; no automatic replay of paid/network inference.
        with self.connect() as db:
            db.execute("UPDATE video_jobs SET status=CASE WHEN status='cancel_requested' THEN 'cancelled' ELSE 'interrupted' END,error_code=CASE WHEN status='cancel_requested' THEN NULL ELSE 'restart' END,updated_at=now() WHERE status IN ('running','cancel_requested')")
        self.thread = threading.Thread(target=self.loop, name="storyboard-queue", daemon=True)
        self.thread.start()
        self.watchdog = threading.Thread(target=self.watch, name="storyboard-deadlines", daemon=True)
        self.watchdog.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=5)
        if self.watchdog:
            self.watchdog.join(timeout=5)

    def create(self, account_id, provider, model, request, idempotency_key=None, original_request=None):
        if provider not in self.providers and not (provider=='multi' and self.multi_factory):
            raise ValueError("provider_disabled")
        fingerprint=hashlib.sha256(json.dumps([provider,model,request if original_request is None else original_request],
            sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
        job_id=uuid.uuid4()
        with self.connect() as db:
            db.execute('SELECT pg_advisory_xact_lock(4210883)')
            if idempotency_key is not None:
                old=db.execute("SELECT "+FIELDS+",request_fingerprint FROM video_jobs WHERE account_id=%s AND idempotency_key=%s",(account_id,idempotency_key)).fetchone()
                if old:
                    if old[-1]!=fingerprint:raise AIError("idempotency_conflict")
                    return snapshot(old[:-1])
            self.check_capacity(db,account_id)
            if db.execute("SELECT count(*) FROM video_jobs WHERE account_id=%s AND created_at>now()-interval '1 day'",(account_id,)).fetchone()[0]>=30:raise AIError('account_job_limit')
            row=db.execute(
                "INSERT INTO video_jobs (id,account_id,provider,model,request,status,idempotency_key,request_fingerprint) VALUES (%s,%s,%s,%s,%s,'queued',%s,%s) RETURNING "+FIELDS,
                (job_id,account_id,provider,model,Jsonb(request),idempotency_key,fingerprint if idempotency_key is not None else None)).fetchone()
        self.wake.set()
        return snapshot(row)

    @staticmethod
    def check_capacity(db,account_id):
        if db.execute("SELECT count(*) FROM video_jobs WHERE status IN ('queued','running','cancel_requested')").fetchone()[0]>=8:
            raise AIError('queue_full')
        if db.execute("SELECT count(*) FROM video_jobs WHERE account_id=%s AND status IN ('queued','running','cancel_requested')",(account_id,)).fetchone()[0]>=2:
            raise AIError('account_queue_full')

    def resume(self,account_id,job_id,resume_key):
        # Explicit authenticated request only; never replay due to a polling failure.
        with self.connect() as db:
            db.execute('SELECT pg_advisory_xact_lock(4210883)')
            old=db.execute("SELECT "+FIELDS+",resume_key FROM video_jobs WHERE account_id=%s AND id=%s FOR UPDATE",(account_id,job_id)).fetchone()
            if not old:return None
            current=snapshot(old[:-1])
            if old[-1]==resume_key:return current
            successor=uuid.uuid5(uuid.NAMESPACE_URL,"avc-regenerate:"+str(job_id))
            if db.execute("SELECT 1 FROM video_jobs WHERE account_id=%s AND idempotency_key=%s",(account_id,successor)).fetchone():
                raise AIError("job_not_resumable")
            retryable={"provider_timeout","network","upstream","upstream_deadline","incomplete_output","invalid_provider_response","production_contract_invalid","invalid_storyboard","job_deadline","queue_deadline"}
            if current["status"]!="interrupted" and not (current["status"]=="failed" and current["errorCode"] in retryable):
                raise AIError("job_not_resumable")
            if current["attempt"]>=2 or old[-1] is not None:raise AIError("resume_limit")
            self.check_capacity(db,account_id)
            row=db.execute("UPDATE video_jobs SET status='queued',error_code=NULL,result=NULL,resume_key=%s,updated_at=now() WHERE account_id=%s AND id=%s RETURNING "+FIELDS,
                           (resume_key,account_id,job_id)).fetchone()
        self.wake.set()
        return snapshot(row)

    def regenerate(self,account_id,job_id):
        # A new bounded attempt is a new job, not a destructive reset.
        # The source-derived key guarantees that retries/concurrent taps return
        # the same successor, even if the client loses the response.
        key=uuid.uuid5(uuid.NAMESPACE_URL,"avc-regenerate:"+str(job_id))
        with self.connect() as db:
            db.execute('SELECT pg_advisory_xact_lock(4210883)')
            old=db.execute("SELECT provider,model,request,status FROM video_jobs WHERE account_id=%s AND id=%s FOR UPDATE",(account_id,job_id)).fetchone()
            if old is None:return None
            existing=db.execute("SELECT "+FIELDS+" FROM video_jobs WHERE account_id=%s AND idempotency_key=%s",(account_id,key)).fetchone()
            if existing:return snapshot(existing)
            provider,model,request,status=old
            if provider!='multi' or not isinstance(request.get("production"),dict) or status not in ("failed","interrupted","cancelled"):
                raise AIError("job_not_regenerable")
            self.check_capacity(db,account_id)
            if db.execute("SELECT count(*) FROM video_jobs WHERE account_id=%s AND created_at>now()-interval '1 day'",(account_id,)).fetchone()[0]>=30:raise AIError('account_job_limit')
            fingerprint=hashlib.sha256(json.dumps([provider,model,request],sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
            row=db.execute("INSERT INTO video_jobs(id,account_id,provider,model,request,status,idempotency_key,request_fingerprint) VALUES(%s,%s,%s,%s,%s,'queued',%s,%s) RETURNING "+FIELDS,
                (uuid.uuid4(),account_id,provider,model,Jsonb(request),key,fingerprint)).fetchone()
        self.wake.set()
        return snapshot(row)

    def expire(self):
        # A separate watchdog also covers unexpected blocked worker calls.
        # Never change completed jobs or replay requests automatically.
        with self.connect() as db:
            db.execute("""UPDATE video_jobs SET
                status=CASE WHEN status='cancel_requested' THEN 'cancelled' ELSE 'failed' END,
                error_code=CASE WHEN status='cancel_requested' THEN NULL WHEN status='queued' THEN 'queue_deadline' ELSE 'job_deadline' END,
                result=NULL::jsonb,updated_at=now()
                WHERE (status IN ('running','cancel_requested') AND updated_at<now()-interval '6 minutes')
                   OR (status='queued' AND updated_at<now()-interval '30 minutes')""")

    def watch(self):
        while not self.stop.is_set():
            try:self.expire()
            except Exception:log.warning("queue_deadline_check_unavailable")
            self.stop.wait(15)

    def events(self,account_id,after):
        with self.tenant(account_id) as db:
            rows=db.execute("SELECT id,job_id,status,stage,attempt,error_code,occurred_at FROM job_events WHERE account_id=%s AND id>%s ORDER BY id LIMIT 100",(account_id,after)).fetchall()
        events=[dict(zip(("id","jobId","status","stage","attempt","errorCode","occurredAt"),r)) for r in rows]
        return {"events":events,"nextCursor":events[-1]["id"] if events else after}

    def list(self,account_id):
        with self.tenant(account_id) as db:
            rows = db.execute("SELECT "+FIELDS+","+TITLE+" FROM video_jobs WHERE account_id=%s ORDER BY created_at DESC LIMIT 50",(account_id,)).fetchall()
        return [{**snapshot(r[:-1]),"title":r[-1]} for r in rows]

    def by_idempotency_key(self, account_id, key):
        # Read-only, tenant-scoped lookup independent of the recent jobs limit.
        with self.tenant(account_id) as db:
            row = db.execute("SELECT "+FIELDS+" FROM video_jobs WHERE account_id=%s AND idempotency_key=%s",
                             (account_id,key)).fetchone()
        return snapshot(row) if row is not None else None

    def get(self,account_id,job_id):
        with self.tenant(account_id) as db:
            row = db.execute("SELECT "+FIELDS+",result,request,"+TITLE+" FROM video_jobs WHERE account_id=%s AND id=%s",(account_id,job_id)).fetchone()
        if row is None:return None
        detail={**snapshot(row[:-3]),"result":row[-3],"title":row[-1]}
        if detail["status"]=="succeeded":
            context=direction_context(row[-2])
            if context is not None:detail["directionContext"]=context
        return detail

    def cancel(self,account_id,job_id):
        with self.tenant(account_id) as db:
            row = db.execute(
                "UPDATE video_jobs SET status=CASE WHEN status='queued' THEN 'cancelled' ELSE 'cancel_requested' END,updated_at=now() WHERE account_id=%s AND id=%s AND status IN ('queued','running') RETURNING "+FIELDS,
                (account_id,job_id)).fetchone()
            # Repeated cancellation is a read, not a heartbeat. In particular
            # cancel_requested must retain its timestamp for watchdog expiry.
            if row is None:
                row=db.execute("SELECT "+FIELDS+" FROM video_jobs WHERE account_id=%s AND id=%s",
                               (account_id,job_id)).fetchone()
        self.wake.set()
        return snapshot(row) if row else None

    def cancelled(self, job_id, attempt=None):
        if self.stop.is_set():
            return True
        with self.connect() as db:
            row = db.execute("SELECT status,attempt FROM video_jobs WHERE id=%s",(job_id,)).fetchone()
        return row is None or row[0] != "running" or (attempt is not None and row[1]!=attempt)

    def claim(self):
        with self.connect() as db:
            # Transaction advisory lock plus partial unique index guard single active task.
            if not db.execute("SELECT pg_try_advisory_xact_lock(4210882)").fetchone()[0]:
                return None
            return db.execute("""
                WITH candidate AS (
                  SELECT id FROM video_jobs WHERE status='queued'
                  AND NOT EXISTS (SELECT FROM video_jobs WHERE status IN ('running','cancel_requested'))
                  ORDER BY created_at,id FOR UPDATE SKIP LOCKED LIMIT 1
                )
                UPDATE video_jobs j SET status='running',attempt=j.attempt+1,updated_at=now()
                FROM candidate WHERE j.id=candidate.id
                RETURNING j.id,j.provider,j.request,j.account_id,j.attempt
            """).fetchone()

    def finish(self, job_id, status, result=None, error=None, attempt=None):
        with self.connect() as db:
            db.execute("""
                UPDATE video_jobs SET
                  status=CASE WHEN status='cancel_requested' THEN 'cancelled' ELSE %s END,
                  result=CASE WHEN status='cancel_requested' THEN NULL::jsonb ELSE %s::jsonb END,
                  error_code=CASE WHEN status='cancel_requested' THEN NULL ELSE %s END,
                  updated_at=now() WHERE id=%s AND status IN ('running','cancel_requested')
                    AND (%s::integer IS NULL OR attempt=%s::integer)
            """,(status,Jsonb(result) if result is not None else None,error,job_id,attempt,attempt))

    def run_one(self):
        row = self.claim()
        if row is None:
            return False
        job_id,provider,request,account_id,attempt = row
        deadline=time.monotonic()+330
        def expired():
            return time.monotonic()>=deadline
        def cancelled():
            return expired() or self.cancelled(job_id,attempt)
        def finish(status,result=None,error=None):
            self.finish(job_id,status,result,error,attempt=attempt)
        try:
            adapter = self.multi_factory(account_id) if provider=='multi' and self.multi_factory else self.providers.get(provider)
            if adapter is None:
                finish("failed",error="provider_disabled")
                return True
            result = adapter.generate(request,cancelled)
            if cancelled():
                raise Cancelled()
            finish("succeeded",result)
        except Cancelled:
            if expired():finish("failed",error="job_deadline")
            else:finish("interrupted" if self.stop.is_set() else "cancelled")
        except AIError as e:
            stage=(request.get("production") or {}).get("operation")
            if stage not in ("idea","outline","episode","scene"):stage="storyboard"
            log.warning("job_failed id=%s provider=%s stage=%s code=%s",job_id,provider,stage,e.code)
            finish('failed',error=e.code)
        except InvalidStoryboard:
            finish("failed",error="invalid_storyboard")
        except Exception:
            # Do not emit provider response bodies, prompts or credentials.
            log.warning("job_failed id=%s provider=%s",job_id,provider)
            finish("failed",error="provider_error")
        return True

    def loop(self):
        while not self.stop.is_set():
            try:
                if self.run_one():
                    continue
            except Exception:
                log.warning("queue_database_unavailable")
            self.wake.wait(8)
            self.wake.clear()
