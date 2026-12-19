"""Fixed, hash-bound operations. Root only handles immutable data and pointers."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

HOST = "instance-hunter-amd-84a37a26"
MCP = Path("/opt/avc-auth0-mcp")
WORKER = Path("/opt/avc-render")
PROJECT = Path("/var/lib/ai-video-creator/project-config")
MIGRATION_ROOT = Path("/var/backups/ai-video-creator")
ENV = {"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C","HOME":"/nonexistent"}

def require(ok):
    if not ok: raise RuntimeError("reviewed asset precondition")

def digest(raw):
    return hashlib.sha256(raw).hexdigest()

def directory(path):
    require(path.resolve() == path)
    for p in (path, *path.parents):
        st=p.lstat()
        require(stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022)

def read(path, limit=262144):
    directory(path.parent)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and not st.st_mode&0o022 and 0<st.st_size<=limit)
        raw=f.read(limit+1)
    require(len(raw)<=limit)
    return raw

def sync(path):
    fd=os.open(path,os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)

def atomic(path,raw,mode=0o644):
    directory(path.parent)
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as out:
            out.write(raw);out.flush();os.fchmod(out.fileno(),mode);os.fsync(out.fileno())
        os.replace(tmp,path);sync(path.parent)
    finally: Path(tmp).unlink(missing_ok=True)

def run(*args, timeout=30, data=None):
    return subprocess.run(args,cwd="/",env=ENV,input=data,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,check=True,timeout=timeout).stdout.decode().strip()

def worker_revision(revision, expected):
    require(re.fullmatch("[a-f0-9]{40}",revision) and re.fullmatch("[a-f0-9]{64}",expected))
    base=WORKER/"releases"/revision
    directory(base)
    manifest=read(base/"review.json")
    require(digest(manifest)==expected)
    m=json.loads(manifest)
    require(set(m)=={"revision","files"} and m["revision"]==revision and isinstance(m["files"],dict))
    # A reviewed wheelhouse/checkout is staged by the independent operator.
    # No download, installation, archive extraction or executable as root.
    required={"backend/render_service.py","backend/render_worker.py","backend/atelier_renderer.py","backend/render_media.py","backend/cinema_direction.py"}
    require(required<=set(m["files"]) and 0<len(m["files"])<=20000)
    actual=set()
    for p in base.rglob("*"):
        st=p.lstat()
        require(not p.is_symlink() and st.st_uid==0 and not st.st_mode&0o022)
        if p.is_dir():continue
        require(stat.S_ISREG(st.st_mode) and st.st_nlink==1)
        rel=p.relative_to(base).as_posix()
        if rel=="review.json":continue
        actual.add(rel)
        h=m["files"].get(rel)
        require(isinstance(h,str) and re.fullmatch("[a-f0-9]{64}",h))
        require(0<=st.st_size<=2*1024**3)
        with p.open("rb") as f:
            d=hashlib.sha256()
            for chunk in iter(lambda:f.read(1024*1024),b""):d.update(chunk)
        require(d.hexdigest()==h)
    require(actual==set(m["files"]))
    return base

def switch_worker(role,p):
    directory(WORKER)
    require(run("/usr/bin/systemctl","show","ai-video-worker.service","-p","ActiveState","--value") in ("inactive","failed"))
    worker_revision(p["revision"],p["manifest_sha256"])
    pointer=WORKER/"selection.json"
    old=json.loads(read(pointer))
    require(set(old)=={"current","previous"})
    entry={"revision":p["revision"],"manifest_sha256":p["manifest_sha256"]}
    if role=="worker_revert":
        require(old["previous"]==entry)
    require(old["current"]!=entry)
    if old["current"] is not None:
        require(set(old["current"])==set(entry))
        worker_revision(**{"revision":old["current"]["revision"],"expected":old["current"]["manifest_sha256"]})
    # One durable replacement updates both pointers, no half-released state.
    atomic(pointer,json.dumps({"current":entry,"previous":old["current"]},sort_keys=True).encode())

def policy(raw):
    p=json.loads(raw)
    require(type(p) is dict and set(p)=={"profiles"} and type(p["profiles"]) is list and
            0<len(p["profiles"])<=2 and all(type(v) is str and v in ("economy-720","cinema-720") for v in p["profiles"]) and
            len(set(p["profiles"]))==len(p["profiles"]))
    return p

def project(role,p):
    directory(PROJECT)
    dest=PROJECT/"render-policy.json"
    old=read(dest,1024);policy(old)
    require(digest(old)==p["before_sha256"])
    source=PROJECT/("incoming" if role=="project_apply" else "history")/(p["after_sha256"]+".json")
    data=read(source,1024);policy(data)
    require(digest(data)==p["after_sha256"])
    backup=PROJECT/"history"/(digest(old)+".json")
    directory(backup.parent)
    if backup.exists():require(read(backup,1024)==old)
    else:atomic(backup,old)
    atomic(dest,data)

def migrate(p):
    # 008 is already present in this repository. Only a fixed additive migration,
    # requiring an encrypted backup, never caller-supplied SQL or application creds.
    require(p["migration_id"]=="008_task_recovery")
    import release_control as release
    release.idle()
    directory(MIGRATION_ROOT)
    with tempfile.TemporaryDirectory(prefix="avc-migration-",dir=MIGRATION_ROOT) as tmp:
        backup=Path(tmp)
        release.backup_database(backup)
        # Preserve the encrypted backup even if the DB transaction fails.
        permanent=MIGRATION_ROOT/("migration-008-"+backup.name)
        permanent.mkdir(mode=0o700)
        os.replace(backup/"ai_video.gpg",permanent/"ai_video.gpg");sync(permanent);sync(MIGRATION_ROOT)
        run("/usr/sbin/runuser","-u","postgres","--","/usr/bin/psql","-X","-v","ON_ERROR_STOP=1","-d","ai_video",
            timeout=60,data=MIGRATION.encode())

def main(role):
    require(os.geteuid()==0 and os.uname().nodename==HOST and len(sys.argv)==1)
    os.umask(0o077)
    sys.path.insert(0,str(MCP))
    import maintenance_v2 as v
    with open("/run/lock/ai-video-ops.lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        p=v.consume_parameters(role,run)
        if role in ("worker_release","worker_revert"):switch_worker(role,p)
        elif role in ("project_apply","project_restore"):project(role,p)
        elif role=="migration":migrate(p)
        else:raise ValueError("role")
