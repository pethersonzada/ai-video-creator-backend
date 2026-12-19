"""Unprivileged render task operation using the existing tenant and ledger."""
import json
import os
import sys
import time
import uuid
from pathlib import Path

def perform(role, parameters, account, root, db_factory, ledger_type, board_type):
    # Account is a root-operator-selected UUID; never accepted from an MCP request.
    uid=str(uuid.UUID(account))
    ident=str(uuid.UUID(parameters["job_id"]))
    root=Path(root)
    if root.resolve()!=root or not root.is_dir() or root.stat().st_mode&0o077:
        raise RuntimeError('unsafe render root')
    ledger=ledger_type(root)
    if role=="job_cancel":
        if ledger.cancel(uid,ident) is None:raise RuntimeError("task unavailable")
        return
    heartbeat=Path(root)/"worker.ready"
    if not heartbeat.is_file() or not 0<=time.time()-heartbeat.stat().st_mtime<=30:
        raise RuntimeError("worker offline")
    if role=="job_resume":
        if not ledger.get(uid,ident):raise RuntimeError("task unavailable")
        ledger.retry(uid,ident)
        return
    if role!="job_generate":raise ValueError("role")
    # RLS tenant context and explicit account predicate; no privileged DB role.
    with db_factory() as db:
        db.execute("SELECT set_config('app.account_id',%s,true)",(uid,))
        row=db.execute("SELECT result,status FROM video_jobs WHERE account_id=%s AND id=%s",(uid,ident)).fetchone()
    if not row or row[1]!="succeeded" or not isinstance(row[0],dict) or row[0].get("operation") not in ("episode","scene"):
        raise RuntimeError("direction unavailable")
    board=board_type.model_validate(row[0]["production"]).model_dump(exclude_none=True)
    profile=parameters["profile"]
    if profile not in ("economy-720","cinema-720"):raise ValueError("profile")
    if not ledger.for_source(uid,ident,profile):
        ledger.submit(uid,board,profile,source_job=ident)

def main():
    # All parameters are provided by the trusted wrapper on stdin, never
    # command-line arguments. The application environment is not disclosed.
    args=json.load(sys.stdin)
    sys.path.insert(0,"/opt/ai-video-creator/current")
    import psycopg
    from render_worker import Ledger
    from cinema_direction import DirectionBoard
    perform(args["role"],args["parameters"],args["account"],"/var/lib/ai-video-creator/render",
            lambda:psycopg.connect(os.environ["DATABASE_URL"],connect_timeout=4,
                                    options="-c statement_timeout=5000"),Ledger,DirectionBoard)
if __name__=="__main__":main()
