#!/usr/bin/python3
"""One-time, operator-reviewed AVC V2 bootstrap. Invoke with /usr/bin/python3 -I."""
import fcntl, hashlib, json, os, platform, shutil, signal, stat, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

REV="aeff1945f0a96f813fe6fe65ff16fd0b5f9acf29"
RUN_ID=49937702715
WORKFLOW=".github/workflows/avc-maintenance-v2.yml"
WORKFLOW_SHA="6f21d4ab46a9cdb1839e49a9808c394450ddb23f21fd156fd0422dc002147f9e"
REPO="pethersonzada/ai-video-creator-backend"
HOST="instance-hunter-amd-84a37a26"
URL="https://137-131-243-114.sslip.io"
DEST=Path("/opt/avc-auth0-mcp")
STATE=Path("/var/lib/avc-admin-control")
BACKUPS=Path("/var/backups/avc-auth0-mcp")
SYSTEM=Path("/etc/systemd/system")
MCP="avc-auth0-mcp.service"
SOCK="avc-admin-broker.socket"
CHANGES=("operations.py","maintenance_v2.py","adapter_update.py","update_tools.py","broker.py")
BEFORE={
    "adapter_update.py": "6c1e33e83f900a131933a067c6f2fab947bf91c6ebc30883cb74c3e9178575f2",
    "admin_tools.py": "9fd539ccbc3025d2d6246ccc671636748111c748264736fb761575478f27ccdf",
    "broker.py": "9ec986fddb52b3681e2311456ec297edc503eeffd4cb58096d77bac2bac7f205",
    "maintenance.sh": "fca9a87901957b3a1e0398b4bfdc0735f90b686753b62f87c0d4e9fcbda27d5b",
    "operations.py": "b19aaa9a1e27bd81c6454aad912a0e447786d5b2420064f205aebdd1082809bb",
    "policy.py": "ce843dd4c9e7e8fcad276999c3d93587a314c88753dba987290c37ea529680b0",
    "release_control.py": "29b8a03ea07b0155da4b976b1c4acbb33d7f045d557b4925e47d3172e6cfbb34",
    "release_selection.py": "588cb1eeed5e752c7e9950694f38f210d02677f9f21ee4c006683b0eef8b14eb",
    "server.py": "8e7a8a78d37cd298ff2ae1cecbe52161975e19bb8b5153d1ecfcd7ba23cb303f",
    "update_tools.py": "75b10e2d2f2adde665389d58d4066076340fb96a07fc140136be6bec5d5ca5b3"
}
AFTER={
    "adapter_update.py": "2a1129835e8784e4f2c238425997d6bd0e440e28d2d3920c44aab843597859fb",
    "admin_tools.py": "9fd539ccbc3025d2d6246ccc671636748111c748264736fb761575478f27ccdf",
    "backend-release.json": "abfe5497c390ebebb923e57a7afa7259a4d60aa284943ec1c1e82120c4fb248b",
    "broker.py": "f2c478cbfae87a0a810f3ffd500de7cb8ef42303fd4cdc5c6cfc4fad9eb726de",
    "maintenance.sh": "fca9a87901957b3a1e0398b4bfdc0735f90b686753b62f87c0d4e9fcbda27d5b",
    "maintenance_v2.py": "f94daf94448689a76c39fc3cb73e29f213a978838cca00285123777c0e16adc1",
    "operations.py": "5b920bdc0daa7843663a6ea3b675b4193cb6817a04bb2db725b214a9c603f4a7",
    "patch_caddy.py": "5dd50246dfdf7d0da533b416ebbc6e66fe6b5ec0151f80dd71d771c0bc561e74",
    "patch_nginx.py": "4364fdb38f5ac69a43e5a5b366e71b19000647fa26b187b129f437336a78ee34",
    "policy.py": "ce843dd4c9e7e8fcad276999c3d93587a314c88753dba987290c37ea529680b0",
    "release_control.py": "29b8a03ea07b0155da4b976b1c4acbb33d7f045d557b4925e47d3172e6cfbb34",
    "release_selection.py": "588cb1eeed5e752c7e9950694f38f210d02677f9f21ee4c006683b0eef8b14eb",
    "server.py": "8e7a8a78d37cd298ff2ae1cecbe52161975e19bb8b5153d1ecfcd7ba23cb303f",
    "test_adapter_update.py": "2c6c9fa08ee0a1580e8b94d2604a2e5259b2780c440b63215346a82e60e84039",
    "test_admin.py": "94da093d75be4b23609d471b7a440396cc019cd61091007eeaea949d5909d17b",
    "test_nginx.py": "1694720a0ef60840e07dfc63f5e2f8e0d4c4b82c2e6da5194679166d5d1d641e",
    "test_policy.py": "d059a9043fcd44d0606a9bf952dbfdee7190aa02c7d9c4e3e9f510c9fbac301a",
    "test_release_control.py": "41797db71ff5f509fe0857a190c3137e49703f817aa93500f0f594d3a2a7f0a1",
    "test_server.py": "0794de12bc3cd6d8bfde7ee409d65b62982a84413f74c9636454398915486aa6",
    "update_tools.py": "2dc9d65efbc95bddc56fc756e696335bcf7f4de25a629f54431e1a73bc1205fc"
}
UNITS={
    "avc-mcp-adapter-recover.service": "5b31ed3137af9c8ddc82aeacd70ffebbcfeec9cf1819888ad62714125a64a10a",
    "avc-mcp-adapter-recover.timer": "5e7100f9085b2f885334cfdbe1d4042f5dd554e03f9d4f05d9e2355cb2b17a51",
    "avc-mcp-adapter-update.service": "a4f09c0a9c7d36d9af01b67f3bd99b96c3f5c710cd6b9cdc76ca4e2feda9f96e"
}
ENV={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C","HOME":"/nonexistent","PYTHONDONTWRITEBYTECODE":"1"}
LOCKS=[]

def check(ok,reason):
    if not ok:raise RuntimeError(reason)
def sha(raw):return hashlib.sha256(raw).hexdigest()
def run(*args,timeout=35):
    return subprocess.run(args,cwd="/",env=ENV,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,check=True,timeout=timeout).stdout.decode().strip()
def safe(d):
    st=d.lstat()
    check(d.resolve()==d and stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022,"Unsafe directory "+str(d))
def verify(root,hashes):
    for name,h in hashes.items():
        p=root/name
        st=p.lstat()
        check(stat.S_ISREG(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022 and st.st_size<=262144 and
              sha(p.read_bytes())==h,"Unexpected baseline "+name)
def lock(p):
    fd=os.open(p,os.O_RDWR|os.O_NOFOLLOW|os.O_CREAT|os.O_CLOEXEC,0o600)
    LOCKS.append(fd)
    st=os.fstat(fd)
    check(stat.S_ISREG(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022,"Unsafe lock")
    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
def idle():
    for unit in ("avc-admin-restart","avc-admin-backup","avc-admin-deploy","avc-admin-rollback",
                 "avc-mcp-adapter-update","avc-mcp-adapter-recover"):
        check(run("systemctl","show",unit+".service","-p","ActiveState","--value") in ("inactive","failed"),"Unit busy "+unit)
    for name in ("pending.json","pending-selection.json","adapter-update/pending.json","reviewed-pending.json"):
        p=STATE/name
        if p.exists():
            check(not p.is_symlink() and p.stat().st_size<=20000,"Invalid ticket")
            check(json.loads(p.read_bytes())["expires"]<time.time(),"Wait for pending approval to expire")
    for name in ("adapter-update/transaction.json","adapter-update/approved.json","approved-deploy_backend.json","approved-rollback_backend.json"):
        check(not os.path.lexists(STATE/name),"Pending maintenance "+name)
def ready():
    for _ in range(15):
        try:
            if all(run("systemctl","is-active",u)=="active" for u in (MCP,SOCK)) and all(
                run("curl","-q","-sS","--max-time","4","-o","/dev/null","-w","%{http_code}",URL+path)==status
                for path,status in (("/infra/mcp","401"),("/ready","200"),("/health","200"))):return
        except (OSError,subprocess.SubprocessError):pass
        time.sleep(1)
    raise RuntimeError("Readiness failed")
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
def get(url):
    with urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect()).open(
        urllib.request.Request(url,headers={"User-Agent":"AVC-maintenance-v2"}),timeout=20) as response:
        raw=response.read(262145)
    check(0<len(raw)<=262144,"Invalid response size")
    return raw
def ci():
    url=f"https://api.github.com/repos/{REPO}/actions/runs/{RUN_ID}"
    r=json.loads(get(url))
    check(r["id"]==RUN_ID and r["head_sha"]==REV and r["head_branch"]=="infra/mcp-maintenance-v2" and
          r["head_repository"]["full_name"]==REPO and r["event"]=="push" and r["status"]=="completed" and
          r["conclusion"]=="success" and r["path"]==WORKFLOW,"CI mismatch")
    check(sha(get(f"https://raw.githubusercontent.com/{REPO}/{REV}/{WORKFLOW}"))==WORKFLOW_SHA,"CI workflow mismatch")
    jobs=json.loads(get(url+"/jobs?per_page=5"))
    check(jobs["total_count"]==1 and len(jobs["jobs"])==1 and jobs["jobs"][0]["name"]=="regression" and
          jobs["jobs"][0]["conclusion"]=="success","CI job mismatch")
def stage(d):
    for name,h in AFTER.items():
        raw=get(f"https://raw.githubusercontent.com/{REPO}/{REV}/deploy/auth0-mcp/{name}")
        check(sha(raw)==h,"Candidate mismatch "+name)
        p=d/name
        p.write_bytes(raw)
        p.chmod(0o644)
    d.chmod(0o755)
    subprocess.run(["/usr/sbin/runuser","-u","avc-auth0-mcp","--","/usr/bin/env","-i","PATH=/usr/bin:/bin",
        "HOME=/nonexistent",str(DEST/"venv/bin/python"),"-B","-m","unittest","-q","test_adapter_update",
        "test_release_control","test_admin","test_policy","test_server","test_nginx"],check=True,cwd=d,env=ENV,timeout=100)
    verify(d,AFTER)
def sync(d):
    fd=os.open(d,os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)
def replace(src,dst):
    fd,name=tempfile.mkstemp(dir=dst.parent)
    try:
        with os.fdopen(fd,"wb") as target:
            target.write(src.read_bytes());target.flush()
            st=src.stat()
            os.fchown(target.fileno(),st.st_uid,st.st_gid)
            os.fchmod(target.fileno(),stat.S_IMODE(st.st_mode))
            os.fsync(target.fileno())
        os.replace(name,dst);sync(dst.parent)
    finally:Path(name).unlink(missing_ok=True)
def log(backup,result):
    with (backup/"install.jsonl").open("a") as f:
        f.write(json.dumps(dict(revision=REV,run=RUN_ID,utc=int(time.time()),result=result))+"\n")
        f.flush();os.fsync(f.fileno())
    print(result,backup,flush=True)
def restore(backup):
    run("systemctl","stop",MCP,SOCK)
    for n in CHANGES:
        if n in BEFORE:replace(backup/n,DEST/n)
        else:(DEST/n).unlink(missing_ok=True)
    verify(DEST,BEFORE)
    run("systemctl","start",SOCK,MCP)
    ready()
    log(backup,"ROLLED_BACK")
def apply(d,backup):
    for n in CHANGES:
        if n in BEFORE:replace(DEST/n,backup/n)
    verify(backup,{n:BEFORE[n] for n in CHANGES if n in BEFORE})
    log(backup,"PREPARED")
    try:
        run("systemctl","stop",MCP,SOCK)
        idle()
        verify(DEST,BEFORE)
        for n in CHANGES:replace(d/n,DEST/n)
        verify(DEST,{**BEFORE,**{n:AFTER[n] for n in CHANGES}})
        run("systemctl","start",SOCK,MCP)
        ready()
        log(backup,"APPLIED")
    except BaseException:
        for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):signal.signal(sig,signal.SIG_IGN)
        try:restore(backup)
        except BaseException:
            log(backup,"RECOVERY_REQUIRED")
            raise
        raise
def main():
    os.umask(0o077)
    check(os.geteuid()==0 and platform.node()==HOST and platform.machine()=="x86_64" and sys.stdin.isatty() and len(sys.argv)==1,"Invalid target or session")
    check('VERSION_ID="22.04"' in Path("/etc/os-release").read_text(),"Unexpected OS")
    for d in (DEST,STATE,STATE/"adapter-update",BACKUPS,SYSTEM):safe(d)
    verify(DEST,BEFORE);verify(SYSTEM,UNITS)
    check(not os.path.lexists(DEST/"maintenance_v2.py"),"V2 present")
    idle();ready();ci()
    with tempfile.TemporaryDirectory(prefix="avc-v2-",dir="/var/tmp") as tmp:
        d=Path(tmp)
        stage(d)
        print("V2",REV,"CI",RUN_ID,"Changed",CHANGES)
        print("Requires independent review of privileged files and rollback. No custom reviewed units are provisioned.")
        check(input("Após revisão independente, digite INSTALAR-AVC-V2 para aprovar esta revisão: ")=="INSTALAR-AVC-V2","Cancelled")
        for p in (Path("/run/lock/ai-video-ops.lock"),STATE/"ticket.lock",STATE/"adapter-update/lock"):lock(p)
        idle();verify(DEST,BEFORE);verify(SYSTEM,UNITS);verify(d,AFTER)
        check(not os.path.lexists(DEST/"maintenance_v2.py"),"V2 present")
        ready()
        backup=Path(tempfile.mkdtemp(prefix="maintenance-v2.",dir=BACKUPS))
        def interrupted(*args):raise InterruptedError()
        for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):signal.signal(sig,interrupted)
        apply(d,backup)
        print("PASS: verify OAuth, tool discovery, adapter history and backend hashes via MCP")
if __name__=="__main__":main()
