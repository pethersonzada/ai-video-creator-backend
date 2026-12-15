"""Experimental paired executor. Not mounted in the production API.
One explicitly bound account, one outbound HTTPS agent, one attempt at a time.
Ledger keeps independent verification and persistent terminal state.
"""
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Condition
from time import monotonic
import hmac, os, re, secrets
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from render_worker import MAX_BYTES, MAX_FRAMES, RenderError

ID=re.compile(r"[0-9a-f]{32}")
HEX=re.compile(r"[0-9a-f]{64}")
TOKEN=re.compile(r"[A-Za-z0-9_-]{43}")
LIMITS={"mp4":MAX_BYTES,"srt":128*1024}

@dataclass
class Work:
    board:dict
    profile:str
    output:Path
    progress:object
    cancelled:object
    phase:object
    expires:float
    lease:str=field(default_factory=lambda:secrets.token_hex(16))
    agent:str|None=None
    uploaded:set=field(default_factory=set)
    done:bool=False
    failed:bool=False

class Update(BaseModel):
    model_config=ConfigDict(extra="forbid")
    phase:str|None=None
    processed:int|None=Field(default=None,ge=0,le=MAX_FRAMES,strict=True)
    planned:int|None=Field(default=None,ge=1,le=MAX_FRAMES,strict=True)
    encoded:int|None=Field(default=None,ge=0,le=MAX_FRAMES,strict=True)
    total:int|None=Field(default=None,ge=1,le=MAX_FRAMES,strict=True)

class PairedRenderer:
    def __init__(self,token,lease_seconds=25,clock=monotonic):
        if not TOKEN.fullmatch(token):raise ValueError("invalid_pairing_token")
        self.token=token
        self.ttl=lease_seconds
        self.clock=clock
        self.lock=Condition()
        self.work=None
        self.last_seen=None

    def connected(self):
        with self.lock:
            return self.last_seen is not None and self.clock()-self.last_seen<self.ttl

    def authenticate(self,authorization):
        if not hmac.compare_digest(authorization or "", "Bearer "+self.token):
            raise HTTPException(401,"executor_unauthorized")

    def active(self):
        w=self.work
        return w if w and not w.done and not w.failed and self.clock()<w.expires and not w.cancelled() else None

    def require(self,agent,lease):
        w=self.active()
        if not w or w.agent!=agent or not hmac.compare_digest(w.lease,lease or ""):
            raise HTTPException(409,"lease_invalid")
        return w

    def render_with_phases(self,board,profile,output,progress,cancelled,phase):
        with self.lock:
            if self.work is not None:raise RenderError("executor_busy")
            w=Work(board,profile,output,progress,cancelled,phase,self.clock()+self.ttl)
            self.work=w
            try:
                while not w.done:
                    if not self.active():raise RenderError("executor_lost")
                    self.lock.wait(.25)
            finally:
                self.work=None
                self.lock.notify_all()

    def router(self):
        router=APIRouter(prefix="/experimental/executor/v1")
        def identity(authorization,agent):
            self.authenticate(authorization)
            if not ID.fullmatch(agent or ""):raise HTTPException(400,"agent_id")
        @router.post("/claim")
        def claim(authorization:str|None=Header(default=None),x_agent:str|None=Header(default=None)):
            identity(authorization,x_agent)
            with self.lock:
                w=self.active()
                if w and w.agent not in (None,x_agent):return {"task":None}
                self.last_seen=self.clock()
                if not w:return {"task":None}
                w.agent=x_agent
                self.last_seen=self.clock()
                w.expires=self.last_seen+self.ttl
                return {"task":{"lease":w.lease,"board":w.board,"profile":w.profile}}
        @router.post("/heartbeat")
        def heartbeat(authorization:str|None=Header(default=None),x_agent:str|None=Header(default=None),x_lease:str|None=Header(default=None)):
            identity(authorization,x_agent)
            with self.lock:
                w=self.require(x_agent,x_lease)
                self.last_seen=self.clock()
                w.expires=self.last_seen+self.ttl
                return {"ok":True}
        @router.post("/progress")
        def update(body:Update,authorization:str|None=Header(default=None),x_agent:str|None=Header(default=None),x_lease:str|None=Header(default=None)):
            identity(authorization,x_agent)
            with self.lock:
                w=self.require(x_agent,x_lease)
                try:
                    if body.phase is not None:
                        if body.encoded is not None or body.total is not None:raise RenderError("mixed_progress")
                        w.phase(body.phase,body.processed,body.planned)
                    elif body.encoded is not None and body.total is not None and body.processed is None and body.planned is None:
                        w.progress(body.encoded,body.total)
                    else:raise RenderError("invalid_progress")
                except RenderError:raise HTTPException(409,"progress_rejected") from None
                self.last_seen=self.clock()
                w.expires=self.last_seen+self.ttl
                return {"ok":True}
        @router.put("/result/{kind}")
        async def upload(kind:str,request:Request,authorization:str|None=Header(default=None),x_agent:str|None=Header(default=None),x_lease:str|None=Header(default=None),x_sha256:str|None=Header(default=None)):
            identity(authorization,x_agent)
            if kind not in LIMITS or not HEX.fullmatch(x_sha256 or ""):raise HTTPException(400,"result_metadata")
            try:length=int(request.headers.get("content-length",""))
            except ValueError:raise HTTPException(411,"length_required") from None
            if not 0<length<=LIMITS[kind]:raise HTTPException(413,"result_limit")
            with self.lock:
                w=self.require(x_agent,x_lease)
                root=w.output.parent
            tmp=None
            try:
                size=0;digest=sha256()
                with NamedTemporaryFile(dir=root,prefix=".paired-",delete=False) as f:
                    tmp=Path(f.name)
                    async for chunk in request.stream():
                        size+=len(chunk)
                        if size>length:raise HTTPException(413,"result_limit")
                        with self.lock:self.require(x_agent,x_lease)
                        digest.update(chunk);f.write(chunk)
                if size!=length or not hmac.compare_digest(digest.hexdigest(),x_sha256):
                    raise HTTPException(422,"result_digest")
                with self.lock:
                    w=self.require(x_agent,x_lease)
                    target=w.output if kind=="mp4" else w.output.with_suffix(".srt")
                    os.replace(tmp,target);w.uploaded.add(kind)
                return {"ok":True}
            finally:
                if tmp is not None:tmp.unlink(missing_ok=True)
        @router.post("/finish")
        def finish(authorization:str|None=Header(default=None),x_agent:str|None=Header(default=None),x_lease:str|None=Header(default=None)):
            identity(authorization,x_agent)
            with self.lock:
                w=self.require(x_agent,x_lease)
                if w.uploaded!={"mp4","srt"}:raise HTTPException(409,"incomplete_upload")
                w.done=True;self.lock.notify_all()
                return {"accepted_for_validation":True}
        @router.post("/fail")
        def fail(authorization:str|None=Header(default=None),x_agent:str|None=Header(default=None),x_lease:str|None=Header(default=None)):
            identity(authorization,x_agent)
            with self.lock:
                w=self.require(x_agent,x_lease);w.failed=True;self.lock.notify_all()
                return {"ok":True}
        return router
