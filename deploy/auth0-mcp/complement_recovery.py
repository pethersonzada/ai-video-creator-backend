"""Independent, offline boot recovery for the reviewed complement only."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

DEST=Path("/opt/avc-auth0-mcp")
TRUST=Path("/etc/avc-auth0-mcp/reviewed")
SYSTEM=Path("/etc/systemd/system")
BACKUPS=Path("/var/backups/avc-auth0-mcp")
CONTROL=Path("/etc/avc-auth0-mcp/complement-recovery")
LOCK=Path("/run/lock/ai-video-ops.lock")
CHANGES=("broker.py","release_control.py","maintenance_v2.py","update_tools.py")
ROLES=("worker_start","worker_stop","worker_restart","package_upgrade","worker_release","worker_revert","migration","restore_rehearsal","publish_android","job_generate","job_cancel","job_resume","project_apply","project_restore")
EXTRA=("worker-launch.py","ai-video-worker.service")
HEX=re.compile("[a-f0-9]{64}")

def require(ok,reason):
    if not ok: raise RuntimeError(reason)

def safe_dir(p):
    require(p.resolve()==p,"directory link")
    s=p.lstat()
    require(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022,"directory ownership")

def read(p,limit=262144):
    safe_dir(p.parent)
    fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as f:
        s=os.fstat(f.fileno())
        require(stat.S_ISREG(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022 and s.st_nlink==1 and 0<s.st_size<=limit,"untrusted file")
        raw=f.read(limit+1)
    require(len(raw)<=limit,"oversized file")
    return raw

def digest(data):return hashlib.sha256(data).hexdigest()
def sync(p):
    fd=os.open(p,os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)

def atomic(p,raw,mode=0o600):
    safe_dir(p.parent)
    fd,tmp=tempfile.mkstemp(dir=p.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(raw);f.flush();os.fchmod(f.fileno(),mode);os.fsync(f.fileno())
        os.replace(tmp,p);sync(p.parent)
    finally:Path(tmp).unlink(missing_ok=True)

def boot_id():return Path("/proc/sys/kernel/random/boot_id").read_text().strip()

def expected_names():
    return set(CHANGES)|set(EXTRA)|{n for r in ROLES for n in (r+".payload","avc-reviewed-"+r.replace("_","-")+".service")}

def parse_plan(raw):
    p=json.loads(raw)
    require(type(p) is dict and set(p)=={"revision","before","after"},"plan schema")
    require(type(p["revision"]) is str and re.fullmatch("[a-f0-9]{40}",p["revision"]),"revision")
    require(type(p["before"]) is dict and set(CHANGES)<=set(p["before"]) and set(p["before"])<=set(CHANGES)|{"adapter_update.py","admin_tools.py","maintenance.sh","operations.py","policy.py","release_selection.py","server.py"},"baseline names")
    require(type(p["after"]) is dict and set(p["after"])==expected_names(),"candidate names")
    require(all(type(h) is str and HEX.fullmatch(h) for h in (*p["before"].values(),*p["after"].values())),"hashes")
    return p

def marker(j,name,revision):
    p=j/name
    if not os.path.lexists(p):return False
    require(read(p,128)==(revision+"\n").encode(),"bad marker")
    return True

def new_targets(p):
    for role in ROLES:
        unit="avc-reviewed-"+role.replace("_","-")+".service"
        for path,name in ((TRUST/(role+".payload"),role+".payload"),(SYSTEM/unit,unit)):
            if os.path.lexists(path):
                require(digest(read(path))==p["after"][name],"candidate changed")
                yield path
        m=TRUST/(role+".json")
        if os.path.lexists(m):
            data=json.loads(read(m,4096))
            expect={"role":role,"revision":p["revision"],"unit_sha256":p["after"][unit],"artifact_sha256":p["after"][role+".payload"]}
            require(set(data)==set(expect)|{"expires"} and all(data[k]==v for k,v in expect.items()) and type(data["expires"]) is int,"role manifest changed")
            yield m
    for path,name in ((DEST/"worker-launch.py","worker-launch.py"),(SYSTEM/"ai-video-worker.service","ai-video-worker.service")):
        if os.path.lexists(path):
            require(digest(read(path))==p["after"][name],"auxiliary changed")
            yield path

def restore_offline(j,p):
    """Validate all rollback inputs before changing anything. Idempotent."""
    safe_dir(j)
    prepared=marker(j,"PREPARED",p["revision"])
    targets=list(new_targets(p))
    originals={}
    for n,h in p["before"].items():
        raw=read(DEST/n)
        if prepared and n in CHANGES:
            backup=read(j/n)
            require(digest(backup)==h and digest(raw) in (h,p["after"][n]),"backup or current hash")
            originals[n]=(backup,stat.S_IMODE((j/n).stat().st_mode))
        else:require(digest(raw)==h,"baseline changed")
    if not prepared:require(not targets,"unprepared transaction mutated")
    for target in targets:target.unlink();sync(target.parent)
    for n,(raw,mode) in originals.items():atomic(DEST/n,raw,mode)
    for n,h in p["before"].items():require(digest(read(DEST/n))==h,"rollback hash")
    atomic(j/"ROLLED_BACK",(p["revision"]+"\n").encode())

def run(*args):
    return subprocess.run(args,cwd="/",env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"},stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=30).stdout.decode().strip()

def recover():
    p=parse_plan(read(CONTROL/"plan.json",32768))
    j=BACKUPS/("complement-"+p["revision"])
    if not os.path.lexists(j):return "NO_TRANSACTION"
    safe_dir(j)
    if marker(j,"ROLLED_BACK",p["revision"]):return "ROLLED_BACK"
    if marker(j,"COMMITTED",p["revision"]):return "COMMITTED"
    fd=os.open(LOCK,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    try:
        st=os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022,"lock ownership")
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            # Only a fully staged install on this boot may start its services.
            # A stale marker after power loss cannot authorize this path.
            require(read(j/"START_ALLOWED",128)==(boot_id()+"\n").encode(),"installation in progress")
            return "INSTALLER_START"
        # Never repair beneath a running service. At boot both are inactive.
        for unit in ("avc-auth0-mcp.service","avc-admin-broker.socket"):
            state=run("/usr/bin/systemctl","show",unit,"-p","ActiveState","--value")
            require(state in ("inactive","failed","activating"),"service already active")
        restore_offline(j,p)
        run("/usr/bin/systemctl","daemon-reload")
        return "RECOVERED"
    finally:os.close(fd)

if __name__=="__main__":
    os.umask(0o077)
    try:
        require(os.geteuid()==0 and os.uname().nodename=="instance-hunter-amd-84a37a26","host")
        print("AVC complement recovery:",recover(),flush=True)
    except Exception:
        print("AVC complement recovery refused; independent operator intervention needed",flush=True)
        raise SystemExit(1)
