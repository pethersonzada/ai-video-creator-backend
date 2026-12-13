"""Persistent generation queue for the existing single-worker FastAPI service."""
import hashlib
import json
import logging
import os
import threading
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ai_providers import ProviderError, complete, configured, parse_board

FULL = "Escreva o storyboard completo para este tema."
QUALITY = (
    FULL,
    "Reescreva o storyboard com direção cinematográfica: enquadramento, escala e continuidade.",
    "Refine os acontecimentos para as ações que o motor interpreta. Preserve premissa e personagens.",
    "Revise coerência, originalidade, gancho e desfecho. Devolva o storyboard corrigido.",
)

class Submission(BaseModel):
    theme: str = Field(min_length=3, max_length=500, pattern=r"\S")
    mode: Literal["economy", "quality", "auto"] = "auto"

class Queue:
    def __init__(self, connect, owner):
        self.connect = connect
        self.stop = threading.Event()
        self.cooldown = {}
        self.worker = None
        self.router = APIRouter(prefix="/api", dependencies=[Depends(owner)])
        self.router.add_api_route("/providers", self.providers, methods=["GET"])
        self.router.add_api_route("/jobs", self.submit, methods=["POST"], status_code=202)
        self.router.add_api_route("/jobs/{job_id}", self.get, methods=["GET"])
        self.router.add_api_route("/jobs/{job_id}/cancel", self.cancel, methods=["POST"])

    def start(self):
        if os.getenv("AI_QUEUE_ENABLED") == "1":
            self.stop.clear()
            self.worker = threading.Thread(target=self.run, daemon=True)
            self.worker.start()

    def providers(self):
        rows = []
        for name, model, _ in configured():
            with self.connect() as db:
                usage = db.execute(
                    "SELECT calls, tokens FROM ai_usage WHERE provider=%s AND model=%s AND day=CURRENT_DATE",
                    (name, model),
                ).fetchone() or (0, 0)
            rows.append(dict(provider=name, model=model, calls=usage[0], tokens=usage[1], dailyLimit=20,
                             coolingDown=self.cooldown.get((name, model), 0) > time.monotonic()))
        return {"models": rows, "chatgpt": "awaiting_approval", "monetaryBudget": 0}

    def submit(self, data: Submission):
        if not self.worker or not self.worker.is_alive() or not list(configured()):
            raise HTTPException(503, "Nenhum provedor gratuito foi habilitado.")
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(671802)")
            if db.execute("SELECT count(*) FROM ai_jobs WHERE state IN ('queued','running')").fetchone()[0] >= 8:
                raise HTTPException(429, "Fila cheia.")
            job_id = db.execute("INSERT INTO ai_jobs(theme,mode) VALUES (%s,%s) RETURNING id",
                                (data.theme.strip(), data.mode)).fetchone()[0]
        return {"id": job_id}

    def get(self, job_id: int):
        with self.connect() as db:
            row = db.execute("SELECT state, stage, providers, CASE WHEN state='done' THEN result END "
                             "FROM ai_jobs WHERE id=%s", (job_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Tarefa não encontrada.")
        return dict(zip(("state", "stage", "providers", "storyboard"), row))

    def cancel(self, job_id: int):
        with self.connect() as db:
            db.execute("UPDATE ai_jobs SET state='cancelled' WHERE id=%s AND state IN ('queued','running')", (job_id,))
        return self.get(job_id)

    def reserve(self, job_id, name, model):
        if self.stop.is_set():
            return False
        with self.connect() as db:
            changed = db.execute("UPDATE ai_jobs SET attempts=attempts+1 WHERE id=%s AND state='running' "
                                 "AND attempts<12 RETURNING id", (job_id,)).fetchone()
            if not changed:
                return False
            return bool(db.execute(
                "INSERT INTO ai_usage(provider,model,calls) VALUES (%s,%s,1) "
                "ON CONFLICT(provider,model,day) DO UPDATE SET calls=ai_usage.calls+1 "
                "WHERE ai_usage.calls<20 RETURNING calls", (name, model)).fetchone())

    def generate(self, job_id, theme, mode, stage, board, used):
        phases = QUALITY if mode == "quality" else (FULL,)
        for index in range(stage, len(phases)):
            context = {"theme": theme, "previous": board}
            candidates = list(configured())
            if mode == "quality":
                candidates.sort(key=lambda item: f"{item[0]}/{item[1]}" in used)
            elif mode == "auto":
                with self.connect() as db:
                    usage = db.execute("SELECT provider,model,calls FROM ai_usage WHERE day=CURRENT_DATE").fetchall()
                loads = {(name, model): calls for name, model, calls in usage}
                candidates.sort(key=lambda item: loads.get(item[:2], 0))
            for name, model, key in candidates:
                identity = (name, model)
                cache_key = hashlib.sha256(json.dumps(
                    [1, name, model, phases[index], context], sort_keys=True).encode()).hexdigest()
                with self.connect() as db:
                    cached = db.execute("SELECT board FROM ai_cache WHERE key=%s AND expires_at>now()",
                                        (cache_key,)).fetchone()
                if cached:
                    board = cached[0]
                    break
                if self.cooldown.get(identity, 0) > time.monotonic() or not self.reserve(job_id, name, model):
                    continue
                success = False
                for retry in range(2):
                    try:
                        content, tokens = complete(name, model, key, phases[index], context)
                        with self.connect() as db:
                            db.execute("UPDATE ai_usage SET tokens=tokens+%s WHERE provider=%s AND model=%s "
                                       "AND day=CURRENT_DATE", (tokens, name, model))
                        board = parse_board(content)
                        with self.connect() as db:
                            db.execute("INSERT INTO ai_cache(key,board) VALUES (%s,%s) "
                                       "ON CONFLICT(key) DO UPDATE SET board=excluded.board, "
                                       "expires_at=excluded.expires_at", (cache_key, Jsonb(board)))
                        success = True
                        break
                    except (ValueError, TypeError, RecursionError):
                        break
                    except ProviderError as error:
                        if (retry == 0 and (error.code == 0 or error.code >= 500)
                                and not self.stop.wait(1) and self.reserve(job_id, name, model)):
                            continue
                        self.cooldown[identity] = time.monotonic() + max(60, error.delay)
                        break
                if not success:
                    continue
                break
            else:
                if not self.stop.is_set():
                    self.fail(job_id)
                return
            used.append(f"{name}/{model}")
            with self.connect() as db:
                updated = db.execute(
                    "UPDATE ai_jobs SET stage=%s,result=%s,providers=%s,state=%s WHERE id=%s AND state='running'",
                    (index + 1, Jsonb(board), used, "done" if index + 1 == len(phases) else "running", job_id),
                ).rowcount
            if not updated or self.stop.is_set():
                return

    def fail(self, job_id):
        with self.connect() as db:
            db.execute("UPDATE ai_jobs SET state='failed' WHERE id=%s AND state='running'", (job_id,))

    def run(self):
        while not self.stop.is_set():
            job = None
            try:
                with self.connect() as db:
                    db.execute("DELETE FROM ai_cache WHERE expires_at<=now()")
                    job = db.execute("UPDATE ai_jobs SET state='running' WHERE id=(SELECT id FROM ai_jobs "
                                     "WHERE state IN ('queued','running') ORDER BY id LIMIT 1 "
                                     "FOR UPDATE SKIP LOCKED) RETURNING id,theme,mode,stage,result,providers").fetchone()
                if job:
                    self.generate(*job)
                    continue
            except Exception:
                logging.getLogger(__name__).warning("Fila de IA temporariamente indisponível")
            self.stop.wait(3)
