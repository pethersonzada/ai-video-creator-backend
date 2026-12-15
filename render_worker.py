"""Isolated render-worker ledger. No server endpoint, network, provider key or shell execution.

Use on an authorized separate worker host only. Existing PostgreSQL BYOK queue is unchanged.
SQLite is a single-host proof of the worker boundary, not a replacement for PostgreSQL/RLS.
"""
from contextlib import contextmanager
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import sqlite3
import time
import uuid
from typing import Protocol

from cinema_direction import DirectionBoard
from render_media import verify_media, MediaValidationError

log = logging.getLogger("avc.render")

ACTIVE = ("queued", "running", "cancel_requested")
TERMINAL = ("completed", "failed", "cancelled", "interrupted")
MAX_FRAMES = 2700
MAX_ACTIVE_ACCOUNT = 2
MAX_ACTIVE_TOTAL = 8
MAX_ATTEMPTS = 2
MAX_SECONDS = 1800
MAX_BYTES = 128 * 1024 * 1024
PHASES = ("preparing", "voice", "render_preparation", "rendering", "encoding", "validation")

class RenderError(ValueError):
    pass

AUDIO_ERROR_CODES=frozenset(["voice_setup","voice_phonemes","voice_tokens","voice_inference","voice_alignment","voice_infer","voice_resample","voice_normalize","normalize_input","normalize_filter","normalize_energy","normalize_gain","normalize_output","normalize_peak","master_mix","master_normalize","wave_write","wave_peak","voice_timeline","audio_frame_count","audio_source_format","audio_source_peak","audio_encode","audio_probe","audio_decode","audio_encoded_format","audio_encoded_duration","audio_decoded_length","audio_encoded_metrics","audio_peak","audio_fidelity","audio_report","audio_child","audio_timeout","audio_contract","voice_child","voice_timeout","voice_output","voice_assets","render_child","render_output","audio_mux"])
class RenderAudioError(RenderError):
    def __init__(self,code):
        self.code=code if code in AUDIO_ERROR_CODES else "audio_contract"
        super().__init__(self.code)

class Renderer(Protocol):
    """Trusted installed adapter; never an executable or path supplied by a storyboard."""
    def render(self, board: dict, profile: str, output: Path, progress, cancelled) -> dict: ...

class Ledger:
    def __init__(self, root, clock=time.time):
        self.root = Path(root).resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.clock = clock
        self.db = self.root / "tasks.sqlite3"
        with self.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS tasks(
                id TEXT PRIMARY KEY, account TEXT NOT NULL, board TEXT NOT NULL,
                profile TEXT NOT NULL, state TEXT NOT NULL, frames INTEGER NOT NULL DEFAULT 0,
                total INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
                created REAL NOT NULL, updated REAL NOT NULL, deadline REAL,
                error TEXT, bytes INTEGER, digest TEXT, validation TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS tasks_state ON tasks(state,created)")
            if "source_job" not in {row[1] for row in db.execute("PRAGMA table_info(tasks)")}:
                db.execute("ALTER TABLE tasks ADD COLUMN source_job TEXT")
            columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
            for name, definition in (("phase","TEXT"), ("processed_frames","INTEGER NOT NULL DEFAULT 0"),
                                     ("planned_frames","INTEGER NOT NULL DEFAULT 0"), ("started","REAL"), ("finished","REAL")):
                if name not in columns:
                    db.execute("ALTER TABLE tasks ADD COLUMN "+name+" "+definition)
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS tasks_source ON tasks(account,source_job,profile) WHERE source_job IS NOT NULL")
        os.chmod(self.db, 0o600)

    @contextmanager
    def tx(self):
        db = sqlite3.connect(self.db, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def public(self, row):
        if row is None:
            return None
        result = {k: row[k] for k in ("id","profile","state","frames","total","attempts",
                                    "created","updated","error","bytes","digest")}
        result.update(phase=row["phase"], processedFrames=row["processed_frames"],
                      plannedFrames=row["planned_frames"],
                      validatedFrames=row["frames"] if row["state"]=="completed" else 0,
                      elapsedSeconds=None if row["started"] is None else max(0,int(
                          (row["finished"] if row["finished"] is not None else self.clock())-row["started"])))
        return result

    def submit(self, account, board, profile, source_job=None):
        if not isinstance(account,str) or not 1 <= len(account) <= 128:
            raise RenderError("account")
        if profile not in ("economy-720","cinema-720","cinema-1080"):
            raise RenderError("profile")
        if source_job is not None and str(uuid.UUID(source_job)) != source_job:
            raise RenderError("source_job")
        raw = json.dumps(board, ensure_ascii=False, allow_nan=False)
        if len(raw.encode()) > 96_000:
            raise RenderError("board_size")
        validated = DirectionBoard.model_validate_json(raw).model_dump_json(exclude_none=True)
        now, ident = self.clock(), str(uuid.uuid4())
        with self.tx() as db:
            if source_job is not None:
                old = db.execute("SELECT * FROM tasks WHERE account=? AND source_job=? AND profile=?",
                                 (account,source_job,profile)).fetchone()
                if old:
                    if old["board"] != validated:
                        raise RenderError("source_changed")
                    return self.public(old)
            if db.execute("SELECT count(*) FROM tasks").fetchone()[0] >= 64:
                raise RenderError("storage_limit")
            for where, args, cap in (("",(),MAX_ACTIVE_TOTAL),("AND account=?",(account,),MAX_ACTIVE_ACCOUNT)):
                n = db.execute("SELECT count(*) FROM tasks WHERE state IN ('queued','running','cancel_requested') "+where,args).fetchone()[0]
                if n >= cap:
                    raise RenderError("queue_limit")
            if db.execute("SELECT count(*) FROM tasks WHERE account=? AND created>?",(account,now-86400)).fetchone()[0] >= 10:
                raise RenderError("daily_limit")
            db.execute("INSERT INTO tasks(id,account,board,profile,state,created,updated,source_job) VALUES(?,?,?,?,'queued',?,?,?)",
                       (ident,account,validated,profile,now,now,source_job))
        return self.get(account,ident)

    def get(self, account, ident):
        with self.tx() as db:
            return self.public(db.execute("SELECT * FROM tasks WHERE account=? AND id=?",(account,ident)).fetchone())

    def for_source(self, account, source_job, profile):
        with self.tx() as db:
            return self.public(db.execute("SELECT * FROM tasks WHERE account=? AND source_job=? AND profile=?",
                                          (account,source_job,profile)).fetchone())

    def claim(self, account=None):
        now = self.clock()
        with self.tx() as db:
            if db.execute("SELECT 1 FROM tasks WHERE state IN ('running','cancel_requested')").fetchone():
                return None
            row = db.execute("SELECT * FROM tasks WHERE state='queued' ORDER BY created,id LIMIT 1").fetchone() if account is None else db.execute("SELECT * FROM tasks WHERE state='queued' AND account=? ORDER BY created,id LIMIT 1",(account,)).fetchone()
            if not row:
                return None
            db.execute("UPDATE tasks SET state='running',attempts=attempts+1,frames=0,total=0,phase='preparing',processed_frames=0,planned_frames=0,started=?,finished=NULL,updated=?,deadline=? WHERE id=?",
                       (now,now,now+MAX_SECONDS,row["id"]))
            return {**self.public(row),"board":json.loads(row["board"]),"attempts":row["attempts"]+1,"state":"running"}

    def progress(self, ident, attempt, frames, total):
        if type(frames) is not int or type(total) is not int or not 0 <= frames <= total <= MAX_FRAMES or total == 0:
            raise RenderError("frame_limit")
        now = self.clock()
        with self.tx() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?",(ident,)).fetchone()
            if not row or row["state"] != "running" or row["attempts"] != attempt or now >= row["deadline"]:
                raise RenderError("cancelled_or_expired")
            if frames < row["frames"] or row["total"] not in (0,total):
                raise RenderError("non_monotonic_progress")
            db.execute("UPDATE tasks SET frames=?,total=?,updated=? WHERE id=?",(frames,total,now,ident))

    def report_phase(self, ident, attempt, phase, processed=None, planned=None):
        """Trusted adapter milestones; never count submitted frames as encoded or validated."""
        if phase not in PHASES:
            raise RenderError("unknown_phase")
        if (processed is None) != (planned is None):
            raise RenderError("invalid_phase_counts")
        if processed is not None and (type(processed) is not int or type(planned) is not int or
                not 0 <= processed <= planned <= MAX_FRAMES or planned == 0 or phase not in ("rendering","encoding")):
            raise RenderError("invalid_phase_counts")
        now = self.clock()
        with self.tx() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?",(ident,)).fetchone()
            if not row or row["state"]!="running" or row["attempts"]!=attempt or now>=row["deadline"]:
                raise RenderError("cancelled_or_expired")
            if row["phase"] in PHASES and PHASES.index(phase)<PHASES.index(row["phase"]):
                raise RenderError("phase_regression")
            p,t=row["processed_frames"],row["planned_frames"]
            if processed is not None:
                if processed<p or t not in (0,planned):
                    raise RenderError("non_monotonic_progress")
                p,t=processed,planned
            db.execute("UPDATE tasks SET phase=?,processed_frames=?,planned_frames=?,updated=? WHERE id=?",
                       (phase,p,t,now,ident))

    def cancelled(self, ident, attempt):
        with self.tx() as db:
            row = db.execute("SELECT state,attempts,deadline FROM tasks WHERE id=?",(ident,)).fetchone()
            return not row or row["state"]!="running" or row["attempts"]!=attempt or self.clock()>=row["deadline"]

    def cancel(self, account, ident):
        with self.tx() as db:
            db.execute("""UPDATE tasks SET state=CASE state WHEN 'queued' THEN 'cancelled'
                       WHEN 'running' THEN 'cancel_requested' ELSE state END,updated=?
                       WHERE id=? AND account=?""",(self.clock(),ident,account))
        return self.get(account,ident)

    def recover(self):
        """Call only after confirming previous process exited; no implicit replay."""
        with self.tx() as db:
            db.execute("""UPDATE tasks SET state=CASE state WHEN 'cancel_requested' THEN 'cancelled'
                       ELSE 'interrupted' END,error='restart',updated=?,finished=?
                       WHERE state IN ('running','cancel_requested')""",(self.clock(),self.clock()))

    def retry(self, account, ident):
        with self.tx() as db:
            row = db.execute("SELECT * FROM tasks WHERE account=? AND id=?",(account,ident)).fetchone()
            if not row or row["state"] not in ("failed","interrupted") or row["attempts"]>=MAX_ATTEMPTS:
                raise RenderError("retry_not_allowed")
            if db.execute("SELECT count(*) FROM tasks WHERE state IN ('queued','running','cancel_requested')").fetchone()[0] >= MAX_ACTIVE_TOTAL:
                raise RenderError("queue_limit")
            if db.execute("SELECT count(*) FROM tasks WHERE account=? AND state IN ('queued','running','cancel_requested')",(account,)).fetchone()[0] >= MAX_ACTIVE_ACCOUNT:
                raise RenderError("queue_limit")
            db.execute("UPDATE tasks SET state='queued',error=NULL,frames=0,total=0,phase=NULL,processed_frames=0,planned_frames=0,started=NULL,finished=NULL,updated=? WHERE id=?",(self.clock(),ident))
        return self.get(account,ident)

    def path(self, ident, attempt):
        # Only internally generated UUID and attempt; no caller-controlled path.
        if str(uuid.UUID(ident)) != ident or type(attempt) is not int or not 1<=attempt<=MAX_ATTEMPTS:
            raise RenderError("path")
        return self.root / f"{ident}-{attempt}.mp4"

    def run_one(self, adapter: Renderer, account=None):
        job = self.claim(account)
        if job is None:
            return None
        ident, attempt = job["id"],job["attempts"]
        output = self.path(ident,attempt)
        started = time.monotonic()
        phase = "adapter"
        log.warning("render phase=claimed profile=%s attempt=%d", job["profile"], attempt)
        error = "render_failed"
        digest = None
        size = None
        validation = None
        try:
            args=(job["board"],job["profile"],output,
                  lambda f,t:self.progress(ident,attempt,f,t),
                  lambda:self.cancelled(ident,attempt))
            phased=getattr(adapter,"render_with_phases",None)
            if phased is None:
                adapter.render(*args)
            else:
                phased(*args,lambda phase,p=None,t=None:self.report_phase(ident,attempt,phase,p,t))
            if self.cancelled(ident,attempt):
                raise RenderError("cancelled_or_expired")
            if output.is_symlink() or not output.is_file() or not 0 < output.stat().st_size <= MAX_BYTES:
                raise RenderError("output_limit")
            with self.tx() as db:
                row=db.execute("SELECT frames,total FROM tasks WHERE id=?",(ident,)).fetchone()
            if row["frames"] != row["total"] or not row["total"]:
                raise RenderError("incomplete_frames")
            cues=sum(1 for scene in job["board"]["scenes"] for shot in scene["shots"] if shot.get("silence") is None)
            self.report_phase(ident,attempt,"validation")
            phase = "media_validation"
            log.warning("render phase=media_validation elapsed_s=%.1f", time.monotonic()-started)
            validation = verify_media(output,job["profile"],row["total"],cues)
            validation["srt_digest"]=sha256(output.with_suffix(".srt").read_bytes()).hexdigest()
            expected = (1080,1920) if job["profile"]=="cinema-1080" else (720,1280)
            if (validation.get("codec"),validation.get("audio"),validation.get("fps"),
                validation.get("width"),validation.get("height"),validation.get("decoded")) != (
                    "h264","aac",30,*expected,True):
                raise RenderError("invalid_media")
            size = output.stat().st_size
            with output.open("rb") as stream:
                digest = sha256()
                for chunk in iter(lambda:stream.read(65536),b""):
                    digest.update(chunk)
                digest = digest.hexdigest()
            error = None
        except Exception as exc:
            # Only class name, fixed phase, and timing; never exception text or storyboard.
            if isinstance(exc,RenderAudioError):
                error=exc.code
                log.warning("render phase=%s audio_code=%s elapsed_s=%.1f", phase,error,time.monotonic()-started)
            if isinstance(exc,MediaValidationError):
                log.warning("render phase=%s validation_code=%s elapsed_s=%.1f", phase, exc.code, time.monotonic()-started)
            log.warning("render phase=%s exception=%s elapsed_s=%.1f", phase, type(exc).__name__, time.monotonic()-started)
        with self.tx() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?",(ident,)).fetchone()
            if row["attempts"] != attempt or row["state"] not in ("running","cancel_requested"):
                output.unlink(missing_ok=True)
                output.with_suffix('.srt').unlink(missing_ok=True)
                return None
            if row["state"]=="cancel_requested":
                state,error="cancelled","cancelled"
            elif self.clock()>=row["deadline"]:
                state,error="failed","time_limit"
            elif error or row["total"]==0 or row["frames"]!=row["total"]:
                state,error="failed",error or "render_failed"
            else:
                state="completed"
            if state!="completed":
                output.unlink(missing_ok=True)
                output.with_suffix('.srt').unlink(missing_ok=True)
                size=digest=validation=None
            else:
                os.chmod(output,0o600)
                os.chmod(output.with_suffix('.srt'),0o600)
            db.execute("""UPDATE tasks SET state=?,error=?,bytes=?,digest=?,validation=?,updated=?,finished=?
                          WHERE id=?""",(state,error,size,digest,json.dumps(validation),self.clock(),self.clock(),ident))
        log.warning("render phase=terminal state=%s elapsed_s=%.1f", state, time.monotonic()-started)
        return state

    def open_result(self, account, ident, kind='mp4'):
        if kind not in ('mp4','srt'):
            raise RenderError('invalid_result_kind')
        with self.tx() as db:
            row=db.execute("SELECT * FROM tasks WHERE id=? AND account=? AND state='completed'",(ident,account)).fetchone()
            if not row:
                raise RenderError("not_found")
            path=self.path(ident,row["attempts"])
            if kind=='srt':
                path=path.with_suffix('.srt')
            fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
            stream=os.fdopen(fd,"rb")
            try:
                if kind=='mp4' and os.fstat(fd).st_size!=row["bytes"]:
                    raise RenderError("result_changed")
                digest=sha256()
                for chunk in iter(lambda:stream.read(65536),b""):
                    digest.update(chunk)
                expected=row['digest'] if kind=='mp4' else json.loads(row['validation'])['srt_digest']
                if digest.hexdigest()!=expected:
                    raise RenderError("result_changed")
                stream.seek(0)
                return stream
            except BaseException:
                stream.close()
                raise
