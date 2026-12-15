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
    # No Kaggle, notebook or public CI runner may serve the owner queue.
    p.add_argument("--authorized-provider",choices=("oci-always-free","modal-starter"),required=True)
    a=p.parse_args()
    # Separate operator configuration; never infer authorization from a token.
    import os
    if os.environ.get("AVC_REMOTE_ACCOUNT")!=a.account:
        raise ValueError("remote_account_not_configured")
    root=Path(a.root).resolve()
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    token=Path(a.token_file)
    if root.stat().st_mode&0o077 or token.is_symlink() or token.stat().st_mode&0o077:raise ValueError("private_files_required")
    ledger=Ledger(root)
    broker=PairedRenderer(token.read_text().strip())
    app=FastAPI();app.include_router(broker.router())
    stop=threading.Event()
    marker=root/"worker.ready"
    def run():
        while not stop.is_set():
            # Keep jobs queued until an authenticated remote executor is present.
            if not broker.connected() or ledger.run_one(broker,account=a.account) is None:
                stop.wait(.5)
    def heartbeat():
        while not stop.is_set():
            if broker.connected():
                marker.touch(mode=0o600)
            else:
                marker.unlink(missing_ok=True)
            stop.wait(1)
    with (root/"worker.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        marker.unlink(missing_ok=True)
        ledger.recover()
        threads=[threading.Thread(target=f,daemon=True) for f in (run,heartbeat)]
        for t in threads:t.start()
        try:uvicorn.run(app,host="127.0.0.1",port=8444,ssl_certfile=a.tls_cert,ssl_keyfile=a.tls_key,access_log=False)
        finally:
            stop.set()
            marker.unlink(missing_ok=True)
if __name__=="__main__":main()
