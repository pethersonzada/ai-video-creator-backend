"""Root-held update transaction for one unprivileged adapter. Broker and OAuth policy immutable."""
import fcntl, hashlib, json, os, pathlib, re, secrets, stat, subprocess, sys, tempfile, time, urllib.request
from contextlib import contextmanager
from release_control import atomic, secure_read, require

ROOT=pathlib.Path("/opt/avc-auth0-mcp")
STATE=pathlib.Path("/var/lib/avc-admin-control/adapter-update")
LOCK=pathlib.Path("/run/lock/ai-video-ops.lock")
HOST="instance-hunter-amd-84a37a26"
FILE="admin_tools.py"
UNIT="avc-mcp-adapter-update.service"
REPO="pethersonzada/ai-video-creator-backend"
MAX=65536
ENV={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C","HOME":"/root","PYTHONDONTWRITEBYTECODE":"1"}
SHA=re.compile(r"[0-9a-f]{64}")
REV=re.compile(r"[0-9a-f]{40}")
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
def digest(data):return hashlib.sha256(data).hexdigest()
def current():return secure_read(ROOT/FILE,MAX)
def record(name):return json.loads(secure_read(STATE/name,16000))
def put(name,data):
    if name=="result.json":
        path=STATE/"history.json"
        history=json.loads(secure_read(path,60000)) if path.exists() else []
        atomic(path,json.dumps((history+[{**data,"utc_epoch":int(time.time())}])[-64:]).encode())
    atomic(STATE/name,json.dumps(data,separators=(",",":")).encode())
def remove(name):(STATE/name).unlink(missing_ok=True)
def ensure_state():
    s=STATE.stat()
    require(not STATE.is_symlink() and stat.S_ISDIR(s.st_mode) and s.st_uid==0 and stat.S_IMODE(s.st_mode)==0o700,"Unsafe updater state")
@contextmanager
def locked():
    ensure_state()
    fd=os.open(STATE/"lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    try:
        s=os.fstat(fd)
        require(stat.S_ISREG(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022,"Unsafe updater lock")
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:os.close(fd)
def unique_pairs(pairs):
    out={}
    for key,value in pairs:
        require(key not in out,"Duplicate manifest field")
        out[key]=value
    return out
def validate(raw):
    require(isinstance(raw,str) and len(raw)<=2048,"Invalid manifest")
    p=json.loads(raw,object_pairs_hook=unique_pairs)
    require(type(p) is dict and set(p)=={"revision","before_sha256","after_sha256"},"Invalid manifest fields")
    require(isinstance(p["revision"],str) and REV.fullmatch(p["revision"]),"Invalid revision")
    require(all(isinstance(p[k],str) and SHA.fullmatch(p[k]) for k in ("before_sha256","after_sha256")),"Invalid hash")
    require(p["before_sha256"]!=p["after_sha256"],"No change")
    return p
WORKFLOW=".github/workflows/avc-maintenance-v2.yml"
WORKFLOW_SHA="dbc0284d25cbfe94c73b8b2e318997b6664233ca0ad4538a5e1cb4b94f88fdb0"
def fetch(url):
    with urllib.request.build_opener(NoRedirect()).open(urllib.request.Request(url,headers={"User-Agent":"AVC-maintenance"}),timeout=3) as r:
        data=r.read(262145)
    require(0<len(data)<=262144,"Response size")
    return data
def verify_ci(revision):
    require(REV.fullmatch(revision),"Revision")
    api=f"https://api.github.com/repos/{REPO}/actions"
    runs=json.loads(fetch(f"{api}/workflows/avc-maintenance-v2.yml/runs?head_sha={revision}&event=push&per_page=1"))["workflow_runs"]
    require(len(runs)==1,"CI missing")
    r=runs[0]
    require(r["head_sha"]==revision and r["head_branch"]=="infra/mcp-maintenance-v2" and
        r["head_repository"]["full_name"]==REPO and r["event"]=="push" and r["status"]=="completed" and
        r["conclusion"]=="success" and r["path"]==WORKFLOW and type(r["id"]) is int,"CI provenance")
    require(digest(fetch(f"https://raw.githubusercontent.com/{REPO}/{revision}/{WORKFLOW}"))==WORKFLOW_SHA,"CI workflow")
    jobs=json.loads(fetch(f"{api}/runs/{r['id']}/jobs?per_page=5"))
    require(jobs["total_count"]==1 and len(jobs["jobs"])==1 and jobs["jobs"][0]["name"]=="regression" and jobs["jobs"][0]["conclusion"]=="success","CI job")
    return r["id"]
def download(revision):
    verify_ci(revision)
    url=f"https://raw.githubusercontent.com/{REPO}/{revision}/deploy/auth0-mcp/{FILE}"
    with urllib.request.build_opener(NoRedirect()).open(urllib.request.Request(url,headers={"User-Agent":"AVC-adapter-update"}),timeout=5) as r:
        raw=r.read(MAX+1)
    require(0<len(raw)<=MAX,"Adapter size")
    return raw
def run(*args,timeout=10):
    p=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,cwd="/",env=ENV,timeout=timeout,check=True)
    return p.stdout.decode("utf-8","replace").strip()
def active():
    return run("/usr/bin/systemctl","show",UNIT,"-p","ActiveState","--value") not in ("inactive","failed")
def no_active_approval():
    if (STATE/"approved.json").exists():
        prior=record("approved.json")
        require(type(prior.get("expires")) is int and prior["expires"]<int(time.time()),"Approved update pending")
        remove("approved.json")
def prepare(manifest=None,rollback=False):
    with locked():
        require(not active() and not (STATE/"transaction.json").exists(),"Update busy or needs recovery")
        no_active_approval()
        old=current()
        if rollback:
            last=record("last.json")
            candidate=secure_read(STATE/"last.py",MAX)
            require(digest(old)==last["after_sha256"] and digest(candidate)==last["before_sha256"],"Rollback baseline mismatch")
            p={"revision":last["revision"],"before_sha256":digest(old),"after_sha256":digest(candidate)}
        else:
            p=validate(manifest)
            require(digest(old)==p["before_sha256"],"Installed adapter changed")
            candidate=download(p["revision"])
        require(digest(candidate)==p["after_sha256"],"Adapter hash mismatch")
        compile(candidate,FILE,"exec") # syntax only; never execute candidate as root
        atomic(STATE/"candidate.py",candidate)
        op="rollback_adapter" if rollback else "update_adapter"
        phrase="CONFIRM "+op+" "+secrets.token_hex(8)
        t={**p,"operation":op,"confirmation":phrase,"expires":int(time.time())+300}
        put("pending.json",t)
        return {**p,"operation":op,"file":FILE,"repository":REPO,"confirmation":phrase,"expires_in_seconds":300,
                "effect":"Replace only the unprivileged MCP adapter; restart MCP; immutable root broker, OAuth and configuration; no backend deployment.","requires_explicit_owner_approval":True}
def execute(op,confirmation):
    with locked():
        require(not active() and not (STATE/"transaction.json").exists(),"Update busy or needs recovery")
        no_active_approval()
        p=record("pending.json")
        require(op in ("update_adapter","rollback_adapter") and p["operation"]==op and type(p["expires"]) is int and p["expires"]>=int(time.time()) and isinstance(confirmation,str) and secrets.compare_digest(confirmation,p["confirmation"]),"Invalid or expired confirmation")
        require(digest(current())==p["before_sha256"] and digest(secure_read(STATE/"candidate.py",MAX))==p["after_sha256"],"Approval baseline changed")
        remove("pending.json")
        p.pop("confirmation");put("approved.json",p)
        try:run("/usr/bin/systemctl","start","--no-block",UNIT)
        except Exception:remove("approved.json");raise
        return {"operation":op,"accepted":True,"completed":False,"unit":UNIT,"check":"mcp_update_status"}
def status():
    ensure_state()
    out={"enabled":True,"permitted_file":FILE,"root_broker_update_enabled":False,"oauth_policy_update_enabled":False,
         "installed_adapter_sha256":digest(current()),"transaction_pending":(STATE/"transaction.json").exists(),"approval_pending":(STATE/"approved.json").exists()}
    if (STATE/"result.json").exists():out["last_result"]=record("result.json")
    return out
def smoke(candidate):
    # A separate unprivileged process, bounded timeout and fixture credentials; no sudo or live token.
    with tempfile.TemporaryDirectory(prefix="avc-adapter-",dir="/var/tmp") as td:
        d=pathlib.Path(td);d.chmod(0o755)
        (d/FILE).write_bytes(candidate)
        # Only immutable helper modules from the installed runtime.
        for n in ("operations.py","maintenance_v2.py","release_control.py"):
            (d/n).write_bytes(secure_read(ROOT/n,MAX))
        for module in d.glob("*.py"):
            module.chmod(0o644)
        code="import admin_tools as a; from operations import READ_OPS; assert callable(a.register) and set(READ_OPS)<=set(a.TOOL_NAMES); assert set(('prepare_operation','execute_operation','prepare_release','confirm_release','file_read','file_write','workspace_list','auth_scopes'))<=set(a.TOOL_NAMES)"
        p=subprocess.run(["/usr/sbin/runuser","-u","avc-auth0-mcp","--","/usr/bin/env","-i","HOME=/nonexistent","PATH=/usr/bin:/bin","PYTHONDONTWRITEBYTECODE=1",str(ROOT/"venv/bin/python"),"-B","-c",code],cwd=d,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=ENV,timeout=20)
        require(p.returncode==0,"Adapter import contract failed")
def ready():
    for _ in range(15):
        try:
            require(run("/usr/bin/systemctl","is-active","avc-auth0-mcp.service")=="active","Service not active")
            http=run("/usr/bin/curl","-sS","--max-time","3","-o","/dev/null","-w","%{http_code}","https://137-131-243-114.sslip.io/infra/mcp")
            require(http=="401","MCP auth challenge failed")
            require(run("/usr/bin/curl","-sS","--max-time","3","-o","/dev/null","-w","%{http_code}","https://137-131-243-114.sslip.io/ready")=="200","AVC readiness failed")
            return
        except (RuntimeError,subprocess.SubprocessError):time.sleep(1)
    raise RuntimeError("MCP readiness failed")
def recover_locked():
    if not (STATE/"transaction.json").exists():return
    p=record("transaction.json")
    old=secure_read(STATE/"prior.py",MAX)
    require(digest(old)==p["before_sha256"],"Recovery hash mismatch")
    actual=digest(current())
    require(actual in (p["before_sha256"],p["after_sha256"]),"Unexpected adapter change; preserve recovery")
    atomic(ROOT/FILE,old,0o644)
    run("/usr/bin/systemctl","restart","avc-auth0-mcp.service",timeout=30)
    ready()
    put("result.json",{"operation":p["operation"],"status":"rolled_back","adapter_sha256":digest(old)})
    remove("transaction.json");remove("prior.py")
def apply_locked():
    p=record("approved.json");remove("approved.json")
    put("result.json",{"status":"preflight","revision":p["revision"],"operation":p["operation"]})
    require(p["operation"] in ("update_adapter","rollback_adapter") and type(p["expires"]) is int and p["expires"]>=int(time.time()),"Expired approval")
    old=current();candidate=secure_read(STATE/"candidate.py",MAX)
    require(digest(old)==p["before_sha256"] and digest(candidate)==p["after_sha256"],"Approved hash mismatch")
    for u in ("restart","backup","deploy","rollback"):
        require(run("/usr/bin/systemctl","show",f"avc-admin-{u}.service","-p","ActiveState","--value") in ("inactive","failed"),"Backend maintenance active")
    put("result.json",{"operation":p["operation"],"status":"testing"})
    smoke(candidate)
    atomic(STATE/"prior.py",old)
    put("transaction.json",p)
    try:
        atomic(ROOT/FILE,candidate,0o644)
        put("result.json",{"status":"restart","revision":p["revision"]})
        run("/usr/bin/systemctl","restart","avc-auth0-mcp.service",timeout=30)
        ready()
        require(digest(current())==p["after_sha256"],"Installed adapter changed")
        atomic(STATE/"last.py",old)
        put("last.json",p)
        put("result.json",{"operation":p["operation"],"status":"applied","adapter_sha256":p["after_sha256"],"revision":p["revision"],"authenticated_smoke":False})
        remove("transaction.json");remove("prior.py")
    except BaseException:
        recover_locked()
        raise
def main():
    require(os.geteuid()==0 and os.uname().nodename==HOST and len(sys.argv)==2 and sys.argv[1] in ("apply","recover"),"Invalid host or operation")
    with open(LOCK,"a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX if sys.argv[1]=="recover" else fcntl.LOCK_EX|fcntl.LOCK_NB)
        with locked():
            if sys.argv[1]=="recover":recover_locked()
            else:
                try:apply_locked()
                except BaseException as err:
                    if not (STATE/"transaction.json").exists():
                        # Preserve rollback result if the failure occurred after the swap.
                        try:already=record("result.json").get("status")=="rolled_back"
                        except Exception:already=False
                        if not already:
                            category=type(err).__name__
                            put("result.json",{"status":"failed_before_swap","error":category if category in ("RuntimeError","PermissionError","FileNotFoundError","CalledProcessError","TimeoutExpired","ValueError","OSError") else "other"})
                    raise
if __name__=="__main__":main()
