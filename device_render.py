"""Single-use, short-lived handoff to the device's local renderer.

Only a validated completed episode or scene revision can be redeemed. No account bearer, provider key or
database credential is delivered to the browser. A restart invalidates tickets.
"""
import hashlib
import os
import secrets
import threading
import time
import uuid
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from cinema_direction import DirectionBoard

TTL = 180
CAPACITY = 32

def enabled():
    return os.environ.get("AVC_DEVICE_RENDER") == "1"

class Redemption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")

def make_router(account, get_job, live_session):
    router = APIRouter()
    lock = threading.Lock()
    grants = {}
    def digest(ticket):
        return hashlib.sha256(ticket.encode("ascii")).digest()
    def prune(now):
        for key in [k for k,v in grants.items() if v[3] <= now]:
            del grants[key]
    def get_board(uid, ident):
        job = get_job(uid, ident)
        if job is None:
            raise HTTPException(404,"job_not_found")
        result = job.get("result") or {}
        if job.get("status") != "succeeded" or result.get("operation") not in ("episode","scene"):
            raise HTTPException(409,"direction_not_completed")
        try:
            return DirectionBoard.model_validate(result["production"]).model_dump(exclude_none=True)
        except (ValueError,KeyError,TypeError):
            raise HTTPException(422,"invalid_storyboard") from None

    @router.post("/api/jobs/{ident}/device-render")
    def issue(ident: uuid.UUID, user=Depends(account)):
        if not enabled():
            raise HTTPException(503,"device_render_unavailable")
        get_board(user["id"],ident)
        now=time.monotonic()
        ticket=secrets.token_urlsafe(32)
        with lock:
            prune(now)
            # One outstanding grant per account/job, with a small global limit.
            for key in [k for k,v in grants.items() if v[0]==user["id"] and v[2]==ident]:
                del grants[key]
            if len(grants)>=CAPACITY or sum(v[0]==user["id"] for v in grants.values())>=3:
                raise HTTPException(429,"device_render_limit")
            grants[digest(ticket)]=(user["id"],user["session"],ident,now+TTL)
        return {"ticket":ticket,"expiresIn":TTL}

    @router.post("/api/device-render/redeem")
    def redeem(request: Redemption):
        if not enabled():
            raise HTTPException(503,"device_render_unavailable")
        with lock:
            prune(time.monotonic())
            grant=grants.pop(digest(request.ticket),None)
        if grant is None or not live_session(grant[0],grant[1]):
            raise HTTPException(401,"handoff_expired")
        board=get_board(grant[0],grant[2])
        return {"jobId":str(grant[2]),"board":board}
    return router
