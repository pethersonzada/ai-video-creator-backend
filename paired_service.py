"""Explicit experimental launcher; never imported by app.py or production service."""
import argparse,fcntl,threading,time
from pathlib import Path
from fastapi import FastAPI
import uvicorn
from render_worker import Ledger
from paired_executor import PairedRenderer

def main():
    p=argparse.ArgumentParser()
    for arg in ("root","account","token-file","tls-cert","tls-key"):p.add_argument("--"+arg,required=True)
    a=p.parse_args()
    root=Path(a.root).resolve()
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    token=Path(a.token_file)
    if root.stat().st_mode&0o077 or token.is_symlink() or token.stat().st_mode&0o077:raise ValueError("private_files_required")
    ledger=Ledger(root)
    broker=PairedRenderer(token.read_text().strip())
    app=FastAPI();app.include_router(broker.router())
    stop=threading.Event()
    def run():
        while not stop.is_set():
            (root/"worker.ready").touch(mode=0o600)
            if ledger.run_one(broker,account=a.account) is None:stop.wait(.5)
    def heartbeat():
        while not stop.is_set():
            (root/"worker.ready").touch(mode=0o600);stop.wait(3)
    with (root/"worker.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        ledger.recover()
        threads=[threading.Thread(target=f,daemon=True) for f in (run,heartbeat)]
        for t in threads:t.start()
        try:uvicorn.run(app,host="127.0.0.1",port=8444,ssl_certfile=a.tls_cert,ssl_keyfile=a.tls_key,access_log=False)
        finally:
            stop.set()
            (root/"worker.ready").unlink(missing_ok=True)
if __name__=="__main__":main()
