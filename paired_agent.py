"""Outbound-only experimental executor client. No public inbound listener."""
import argparse,hashlib,os,secrets,threading,time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
import httpx
from atelier_renderer import AtelierRenderer
from cinema_direction import DirectionBoard
from paired_executor import TOKEN

def run_once(client,renderer,agent):
    headers={"X-Agent":agent}
    r=client.post("/claim",headers=headers);r.raise_for_status()
    task=r.json()["task"]
    if task is None:return False
    headers["X-Lease"]=task["lease"]
    board=DirectionBoard.model_validate(task["board"]).model_dump(exclude_none=True)
    lost=threading.Event();stop=threading.Event()
    def post(path,body=None):
        r=client.post(path,headers=headers,json=body);r.raise_for_status()
    def beat():
        while not stop.wait(3):
            try:post("/heartbeat")
            except httpx.HTTPError:lost.set();return
    t=threading.Thread(target=beat,daemon=True);t.start()
    try:
        with TemporaryDirectory(prefix="avc-paired-") as tmp:
            output=Path(tmp)/"result.mp4"
            renderer.render_with_phases(board,task["profile"],output,
                lambda f,total:post("/progress",{"encoded":f,"total":total}),
                lost.is_set,
                lambda p,f=None,total=None:post("/progress",{"phase":p,"processed":f,"planned":total}))
            for kind,path in (("mp4",output),("srt",output.with_suffix(".srt"))):
                if lost.is_set():raise RuntimeError("lease_lost")
                with path.open("rb") as f:
                    digest=hashlib.file_digest(f,"sha256").hexdigest();f.seek(0)
                    r=client.put("/result/"+kind,headers={**headers,"X-Sha256":digest,"Content-Length":str(path.stat().st_size)},content=iter(lambda:f.read(65536),b""))
                    r.raise_for_status()
            post("/finish")
    except Exception:
        try:post("/fail")
        except httpx.HTTPError:pass
        raise
    finally:
        stop.set();t.join()
    return True

def main():
    p=argparse.ArgumentParser()
    for arg in ("url","token-file","ca","checkout","assets","python"):p.add_argument("--"+arg,required=True)
    p.add_argument("--node",default="/usr/bin/node")
    p.add_argument("--authorized-provider",choices=("oci-always-free","modal-starter"),required=True)
    p.add_argument("--once",action="store_true",help="bounded batch invocation; no idle polling")
    a=p.parse_args()
    if os.environ.get("GITHUB_ACTIONS")=="true" or os.environ.get("KAGGLE_KERNEL_RUN_TYPE"):
        raise ValueError("research_runner_not_authorized")
    url=urlsplit(a.url)
    if url.scheme!="https" or not url.hostname or url.username or url.password or url.query or url.fragment or url.path not in ("","/"):
        raise ValueError("https_origin_required")
    token_path=Path(a.token_file)
    if token_path.is_symlink() or token_path.stat().st_mode&0o077:raise ValueError("private_token_file_required")
    token=token_path.read_text().strip()
    if not TOKEN.fullmatch(token):raise ValueError("invalid_pairing_token")
    adapter=AtelierRenderer(a.checkout,a.assets,a.python,a.node)
    with httpx.Client(base_url=a.url.rstrip("/")+"/experimental/executor/v1/",verify=a.ca,headers={"Authorization":"Bearer "+token},timeout=20,follow_redirects=False,trust_env=False) as client:
        agent=secrets.token_hex(16)
        if a.once:
            # Allow the server a short time to claim after authenticated contact.
            for _ in range(10):
                if run_once(client,adapter,agent):return
                time.sleep(.5)
            return
        while True:
            try:
                if not run_once(client,adapter,agent):time.sleep(2)
            except Exception:
                print("executor_attempt_failed",flush=True);time.sleep(2)
if __name__=="__main__":main()
