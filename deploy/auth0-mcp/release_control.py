"""Root-reviewed release manifest; no caller-chosen ref, path, shell or credentials."""
import fcntl,hashlib,json,os,pathlib,re,signal,stat,subprocess,sys,tempfile,time,urllib.request
from pathlib import Path
PLAN=Path("/etc/avc-auth0-mcp/backend-release.json")
STATE=Path("/var/lib/avc-admin-control")
REPO="pethersonzada/ai-video-creator-backend"
BASE=Path("/opt/ai-video-creator")
BACKUPS=Path("/var/backups/ai-video-creator")
SERVICE="ai-video-creator"
ALLOWED={"ai_multi.py","production.py","jobs.py","app.py"}
OPS={"deploy_backend","rollback_backend"}
HEX=re.compile(r"[a-f0-9]{40}")
PHASE="authorize"
ENV={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C","HOME":"/root"}
def require(ok,msg):
    if not ok:raise RuntimeError(msg)
def blob(data):return hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()
def digest(data):return hashlib.sha256(data).hexdigest()
def secure_read(path,limit=256000):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        s=os.fstat(f.fileno())
        require(stat.S_ISREG(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022 and 0<s.st_size<=limit,"Untrusted root-owned file")
        data=f.read(limit+1)
        require(len(data)<=limit,"File exceeds bound")
        return data
def validate_plan(p):
    require(type(p) is dict and set(p)=={"revision","branch","run_id","files","guards"},"Invalid release manifest")
    require(isinstance(p["revision"],str) and HEX.fullmatch(p["revision"]),"Invalid revision")
    require(p["branch"] in ("fix/avc-compact-storyboard","fix/avc-ordered-direction"),"Invalid release branch")
    require(type(p["run_id"]) is int and 0<p["run_id"]<10**13,"Invalid workflow run")
    f,g=p["files"],p["guards"]
    require(type(f) is dict and type(g) is dict and f and set(f).isdisjoint(g) and set(f)|set(g)==ALLOWED,"Invalid source allowlist")
    for v in f.values():
        require(type(v) is dict and set(v)=={"before","after"} and all(isinstance(x,str) and HEX.fullmatch(x) for x in v.values()) and v["before"]!=v["after"],"Invalid source hashes")
    require(all(isinstance(x,str) and HEX.fullmatch(x) for x in g.values()),"Invalid guard hash")
    return p
def plan():
    selected=STATE/"selected-release.json"
    raw=secure_read(selected if selected.exists() else PLAN,16000)
    return validate_plan(json.loads(raw)),digest(raw)
def summary():
    p,d=plan()
    return {"revision":p["revision"],"workflow_run":p["run_id"],"files":p["files"],"guards":p["guards"],"plan_sha256":d,"database_migration":False,"regenerate":False}
def atomic(path,data,mode=0o600):
    fd,name=tempfile.mkstemp(dir=path.parent,prefix=".avc-")
    try:
        with os.fdopen(fd,"wb") as out:out.write(data);out.flush();os.fsync(out.fileno())
        os.chmod(name,mode);os.replace(name,path)
        fd=os.open(path.parent,os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
    finally:
        if os.path.exists(name):os.unlink(name)
def approval_path(state,op):
    require(op in OPS,"Invalid release operation")
    return state/("approved-"+op+".json")
def stage_approval(state,op,expected):
    p,d=plan()
    require(d==expected,"Reviewed release changed")
    dest=approval_path(state,op)
    if dest.exists():
        old=json.loads(secure_read(dest,16000))
        require(type(old.get("expires")) is int and old["expires"]<time.time(),"Existing release approval")
        dest.unlink()
    atomic(dest,json.dumps({"operation":op,"digest":d,"expires":int(time.time())+300}).encode())
def consume(state,op):
    dest=approval_path(state,op)
    record=json.loads(secure_read(dest,16000))
    p,d=plan()
    require(record=={"operation":op,"digest":d,"expires":record.get("expires")} and type(record["expires"]) is int and record["expires"]>=time.time(),"Release approval invalid or expired")
    dest.unlink()
    return p,d
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
def get(url,limit=524288):
    # URL constructed only from fixed repository and validated immutable refs.
    with urllib.request.build_opener(NoRedirect()).open(urllib.request.Request(url,headers={"User-Agent":"AVC-reviewed-release","Accept":"application/json" if "api.github.com" in url else "text/plain"}),timeout=20) as res:
        raw=res.read(limit+1)
    require(len(raw)<=limit,"Remote object exceeds bound")
    return raw
def verify_ci(p):
    url=f"https://api.github.com/repos/{REPO}/actions/runs/{p['run_id']}"
    r=json.loads(get(url))
    require(r.get("head_sha")==p["revision"] and r.get("head_branch")==p["branch"] and r.get("head_repository",{}).get("full_name")==REPO and r.get("status")=="completed" and r.get("conclusion")=="success" and r.get("path","").split("@")[0]==".github/workflows/compact-episode.yml","Candidate CI not approved")
    workflow=get(f"https://raw.githubusercontent.com/{REPO}/{p['revision']}/.github/workflows/compact-episode.yml",16000)
    require(blob(workflow)=="95b23d50699e82d130310a6b56debf2ad7657974","Unreviewed CI workflow")
    jobs=json.loads(get(url+"/jobs?per_page=100"))["jobs"]
    require(len(jobs)==1 and jobs[0].get("name")=="candidate" and jobs[0].get("conclusion")=="success","Candidate job not approved")
def fetch_sources(p):
    data={}
    for name,expected in p["guards"].items():
        raw=get(f"https://raw.githubusercontent.com/{REPO}/{p['revision']}/{name}",256000)
        require(blob(raw)==expected,"CI guard source mismatch")
    for name,hashes in p["files"].items():
        raw=get(f"https://raw.githubusercontent.com/{REPO}/{p['revision']}/{name}",256000)
        require(blob(raw)==hashes["after"],"Pinned source mismatch")
        compile(raw,name,"exec")
        data[name]=raw
    return data
def run(*args,timeout=30):
    p=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=ENV,cwd="/",timeout=timeout,check=True)
    return p.stdout.decode().strip()
def ready():
    for _ in range(20):
        try:
            if all(json.loads(run("curl","-fsS","--max-time","3",url))=={"status":"ready","release":"cinema-production-v1"} for url in ("http://127.0.0.1:8091/ready","https://137-131-243-114.sslip.io/ready")):return
        except (ValueError,subprocess.SubprocessError):pass
        time.sleep(1)
    raise RuntimeError("Service readiness not confirmed")
def idle():
    require(run("runuser","-u","postgres","--","psql","-XAt","-v","ON_ERROR_STOP=1","-d","ai_video","-c","SELECT count(*) FROM video_jobs WHERE status IN ('queued','running','cancel_requested')")=="0","Active jobs; refused")
def current_dir():
    current=(BASE/"current").resolve(strict=True)
    require(current.is_relative_to(BASE) and current!=BASE and current.is_dir() and current.stat().st_uid==0 and not current.stat().st_mode&0o022,"Unexpected source directory")
    require(run("systemctl","show","-p","User","--value",SERVICE)=="ai-video" and Path(run("systemctl","show","-p","WorkingDirectory","--value",SERVICE)).resolve()==current,"Unexpected service")
    return current
def snapshot(current,p):
    return {n:secure_read(current/n) for n in ALLOWED}
def matches(data,p,side):
    return all(blob(data[n])==h[side] for n,h in p["files"].items()) and all(blob(data[n])==h for n,h in p["guards"].items())
BACKUP_KEY=Path("/etc/avc-auth0-mcp/backup-passphrase")
MAX_ARCHIVE=256*1024*1024

def backup_database(dest):
    global PHASE
    secure_read(BACKUP_KEY,4096)
    require(stat.S_IMODE(BACKUP_KEY.stat().st_mode)==0o600,"Invalid backup key permissions")
    # GnuPG agent Unix-domain sockets have a short pathname limit. Never put
    # GNUPGHOME beneath the deeply nested release journal.
    with tempfile.TemporaryDirectory(prefix="avcgpg-",dir="/tmp") as home:
        gpg=["gpg","--homedir",home,"--batch","--yes","--no-tty","--no-symkey-cache","--pinentry-mode","loopback","--passphrase-file",str(BACKUP_KEY)]
        target=dest/"ai_video.gpg"
        require(not os.path.lexists(target),"Backup already exists")
        completed=False
        try:
            PHASE="backup_encrypt"
            dump=subprocess.Popen(["runuser","-u","postgres","--","pg_dump","-Fc","ai_video"],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=ENV)
            try:
                subprocess.run(gpg+["--symmetric","--cipher-algo","AES256","--output",str(target)],stdin=dump.stdout,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=ENV,check=True,timeout=60)
                require(dump.wait(timeout=10)==0 and target.is_file() and 0<target.stat().st_size<=MAX_ARCHIVE,"Encrypted backup failed or exceeds rehearsal limit")
                target.chmod(0o600)
                with target.open("rb") as encrypted:os.fsync(encrypted.fileno())
                sync_dir(dest)
            finally:
                dump.stdout.close()
                if dump.poll() is None:dump.kill();dump.wait()
            # Authenticate the entire ciphertext before consuming the catalog.
            # The plaintext is temporary, root-only, size-bounded and removed on exit.
            PHASE="backup_decrypt"
            archive=Path(home)/"archive.dump"
            subprocess.run(gpg+["--max-output",str(MAX_ARCHIVE),"--output",str(archive),"--decrypt",str(target)],
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=ENV,check=True,timeout=60)
            require(archive.is_file() and 0<archive.stat().st_size<=MAX_ARCHIVE,"Invalid decrypted archive")
            archive.chmod(0o600)
            PHASE="backup_catalog"
            run("pg_restore","--list",str(archive),timeout=30)
            completed=True
        finally:
            if completed:
                PHASE="backup_agent_cleanup"
                run("gpgconf","--homedir",home,"--kill","gpg-agent")
            else:
                try:run("gpgconf","--homedir",home,"--kill","gpg-agent")
                except (OSError,subprocess.SubprocessError):pass
def switch(current,p,prior,target):
    modes={n:stat.S_IMODE((current/n).stat().st_mode) for n in p["files"]}
    stopped=False;changed=[]
    try:
        idle();stopped=True;run("systemctl","stop",SERVICE);idle()
        require(snapshot(current,p)==prior,"Source changed since approval")
        for n in p["files"]:
            changed.append(n)
            atomic(current/n,target[n],modes[n])
        run("systemctl","start",SERVICE);ready()
        require(all(secure_read(current/n)==target[n] for n in p["files"]),"Source verification failed")
    except BaseException:
        if stopped:
            if changed:
                run("systemctl","stop",SERVICE)
                for n in changed:
                    require(secure_read(current/n) in (prior[n],target[n]),"Concurrent source change; preserve journal")
                for n in changed:atomic(current/n,prior[n],modes[n])
            run("systemctl","start",SERVICE);ready()
        raise
def sync_dir(path):
    fd=os.open(path,os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)

def secure_recovery_directory(backup):
    st=backup.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid==0 and stat.S_IMODE(st.st_mode)==0o700,"Invalid recovery directory")

def preserve_incomplete_backup(backup,p,d,data):
    # Called only after the reviewed BEFORE hashes match and the shared lock
    # is held. No deletion, overwrite, or reuse of an unverified backup.
    if not os.path.lexists(backup):return
    secure_recovery_directory(backup.parent)
    secure_recovery_directory(backup)
    require(not any(os.path.lexists(backup/name) for name in ("completed","rolled-back")),"Completed recovery journal exists")
    require(secure_read(backup/"manifest.sha256",256).decode().strip()==d,"Incomplete recovery journal mismatch")
    require(all(secure_read(backup/n)==data[n] for n in p["files"]),"Incomplete recovery sources mismatch")
    archive=Path(tempfile.mkdtemp(prefix=backup.name+".incomplete.",dir=backup.parent))
    os.rename(backup,archive/"journal")
    sync_dir(archive);sync_dir(backup.parent)
    print("Previous incomplete release journal preserved",flush=True)

def apply(p,d,op):
    global PHASE
    PHASE="preflight"
    current=current_dir();data=snapshot(current,p)
    backup=BACKUPS/("mcp-release-"+p["revision"])
    if op=="deploy_backend":
        if matches(data,p,"after"):
            require(secure_read(backup/"manifest.sha256",256).decode().strip()==d,"Missing matching recovery journal")
            print("Exact revision already installed; no action");return
        require(matches(data,p,"before"),"Installed hashes differ from reviewed baseline")
        PHASE="ci_verify"
        verify_ci(p)
        PHASE="source_download"
        target=fetch_sources(p)
        PHASE="preflight"
        idle();ready()
        PHASE="backup_prepare"
        preserve_incomplete_backup(backup,p,d,data)
        backup.mkdir(mode=0o700,exist_ok=False)
        for n in p["files"]:atomic(backup/n,data[n])
        atomic(backup/"manifest.sha256",(d+"\n").encode())
        PHASE="backup_database"
        backup_database(backup)
        PHASE="switch"
        switch(current,p,data,target)
        PHASE="journal_complete"
        atomic(backup/"completed",b"OK\n")
        print("Deployment ready; source hashes confirmed; encrypted DB catalog checked; no regeneration")
    else:
        require(matches(data,p,"after"),"Current sources do not match release")
        require(secure_read(backup/"manifest.sha256",256).decode().strip()==d,"Recovery journal mismatch")
        target={n:secure_read(backup/n) for n in p["files"]}
        require(all(blob(target[n])==p["files"][n]["before"] for n in target),"Recovery source mismatch")
        PHASE="rollback_switch"
        switch(current,p,data,target)
        PHASE="journal_complete"
        atomic(backup/"rolled-back",b"OK\n")
        print("Source rollback and readiness confirmed; database retained")
def main():
    require(os.geteuid()==0 and os.uname().nodename=="instance-hunter-amd-84a37a26" and len(sys.argv)==2 and sys.argv[1] in OPS,"Invalid host or operation")
    def interrupted(*_):raise InterruptedError("Maintenance interrupted")
    signal.signal(signal.SIGTERM,interrupted);signal.signal(signal.SIGINT,interrupted)
    with open("/run/lock/ai-video-ops.lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        p,d=consume(STATE,sys.argv[1]);apply(p,d,sys.argv[1])
if __name__=="__main__":
    try:main()
    except Exception as exc:
        # Only constant diagnostic categories, never credentials or raw subprocess output.
        print("Reviewed maintenance failed: "+type(exc).__name__,file=sys.stderr)
        print("Reviewed maintenance phase: "+PHASE,file=sys.stderr);sys.exit(1)
