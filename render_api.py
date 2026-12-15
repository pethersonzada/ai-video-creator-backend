"""Opt-in authenticated render boundary. No render work inside the API process."""
import os
from pathlib import Path
import time
from typing import Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from starlette.responses import StreamingResponse
from render_worker import Ledger, RenderError
from cinema_direction import DirectionBoard

Profile = Literal["economy-720","cinema-720","cinema-1080"]

class RenderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: Profile = "cinema-720"

def ledger():
    root = os.environ.get("AVC_RENDER_ROOT")
    if not root:
        raise HTTPException(503, "render_unavailable")
    path = Path(root)
    if not path.is_absolute() or not path.is_dir() or path.is_symlink():
        raise HTTPException(503, "render_unavailable")
    try:
        if path.stat().st_mode & 0o077:
            raise HTTPException(503, "render_unavailable")
        return Ledger(path)
    except OSError:
        raise HTTPException(503, "render_unavailable") from None

def online(store, account=None):
    bound=os.environ.get("AVC_REMOTE_ACCOUNT")
    if bound and account!=bound:return False
    try:
        age = time.time() - (store.root / "worker.ready").stat().st_mtime
        return 0 <= age <= 30
    except OSError:
        return False

def available(account=None):
    try:
        return online(ledger(),account)
    except HTTPException:
        return False

def make_router(account, get_job):
    router = APIRouter()

    def owner(user, job_id):
        job = get_job(user["id"], job_id)
        if job is None:
            raise HTTPException(404, "job_not_found")
        result = job.get("result") or {}
        if job.get("status") != "succeeded" or result.get("operation") not in ("episode","scene"):
            raise HTTPException(409, "direction_not_completed")
        try:
            board = DirectionBoard.model_validate(result["production"])
        except (ValueError, KeyError, TypeError):
            raise HTTPException(422, "invalid_storyboard") from None
        return str(user["id"]), board.model_dump(exclude_none=True)

    @router.post("/api/jobs/{job_id}/render", status_code=202)
    def submit(job_id: uuid.UUID, request: RenderRequest, user=Depends(account)):
        uid, board = owner(user, job_id)
        store = ledger()
        existing = store.for_source(uid, str(job_id), request.profile)
        if existing:
            return existing
        if not online(store,uid):
            raise HTTPException(503, "render_worker_offline")
        try:
            return store.submit(uid, board, request.profile, source_job=str(job_id))
        except (RenderError, ValueError) as exc:
            code = str(exc)
            if code not in {"storage_limit","queue_limit","daily_limit","source_changed"}:
                code = "invalid_storyboard"
            raise HTTPException(429 if code in {"storage_limit","queue_limit","daily_limit"} else 409, code) from None

    @router.get("/api/jobs/{job_id}/render")
    def lookup(job_id: uuid.UUID, profile: Profile = "cinema-720", user=Depends(account)):
        uid, _ = owner(user, job_id)
        return {"task": ledger().for_source(uid, str(job_id), profile)}

    @router.get("/api/renders/{ident}")
    def status(ident: uuid.UUID, user=Depends(account)):
        task = ledger().get(str(user["id"]), str(ident))
        if task is None:
            raise HTTPException(404, "render_not_found")
        return task

    @router.post("/api/renders/{ident}/cancel")
    def cancel(ident: uuid.UUID, user=Depends(account)):
        task = ledger().cancel(str(user["id"]), str(ident))
        if task is None:
            raise HTTPException(404, "render_not_found")
        return task

    @router.post("/api/renders/{ident}/retry", status_code=202)
    def retry(ident: uuid.UUID, user=Depends(account)):
        store = ledger()
        uid = str(user["id"])
        if not store.get(uid, str(ident)):
            raise HTTPException(404, "render_not_found")
        if not online(store,uid):
            raise HTTPException(503, "render_worker_offline")
        try:
            return store.retry(uid, str(ident))
        except RenderError:
            raise HTTPException(409, "render_not_resumable") from None

    @router.get("/api/renders/{ident}/media")
    def media(ident: uuid.UUID, user=Depends(account)):
        store = ledger()
        try:
            stream = store.open_result(str(user["id"]), str(ident))
        except (RenderError, OSError):
            raise HTTPException(404, "render_not_found") from None
        size = os.fstat(stream.fileno()).st_size
        def chunks():
            with stream:
                for chunk in iter(lambda: stream.read(65536), b""):
                    yield chunk
        return StreamingResponse(chunks(), media_type="video/mp4", headers={
            "Content-Length": str(size), "Cache-Control": "no-store",
            "Content-Disposition": 'attachment; filename="production.mp4"',
        })

    return router
