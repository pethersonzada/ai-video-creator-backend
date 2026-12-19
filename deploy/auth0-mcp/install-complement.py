#!/usr/bin/python3
"""One-time independent operator-reviewed complement. Never run through MCP."""
import fcntl, hashlib, json, os, platform, pwd, grp, shutil, signal, stat, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
REV="ff665028628f8dfd3076f50ad0ec93685ea60cf6"
RUN_ID=50370089762
WORKFLOW=".github/workflows/avc-complement-restore.yml"
WORKFLOW_SHA="f74f88834eb064c839df0722accd411ae304ebe8d9392468a5f1b3ba258e1c1e"
REPO="pethersonzada/ai-video-creator-backend"
HOST="instance-hunter-amd-84a37a26"
URL="https://137-131-243-114.sslip.io"
DEST=Path("/opt/avc-auth0-mcp")
STATE=Path("/var/lib/avc-admin-control")
BACKUPS=Path("/var/backups/avc-auth0-mcp")
SYSTEM=Path("/etc/systemd/system")
TRUST=Path("/etc/avc-auth0-mcp/reviewed")
MCP="avc-auth0-mcp.service"
SOCK="avc-admin-broker.socket"
# All required roles must be pinned together in the final immutable manifest.
ROLES=("worker_start","worker_stop","worker_restart","package_upgrade","worker_release","worker_revert","migration","restore_rehearsal","publish_android","job_generate","job_cancel","job_resume","project_apply","project_restore")
def role_assets(role):
    if role not in ROLES:raise ValueError("Unexpected role")
    return role+".payload","avc-reviewed-"+role.replace("_","-")+".service"
def require_complete():
    for role in ROLES:
        for name in role_assets(role):
            check(name in AFTER and len(AFTER[name])==64,"Incomplete role manifest: "+name)
    for name in EXTRA:check(name in AFTER and len(AFTER[name])==64,"Incomplete auxiliary manifest: "+name)
USER="avc-restore"
CHANGES=("broker.py","release_control.py","maintenance_v2.py","update_tools.py")
EXTRA={"worker-launch.py":DEST,"ai-video-worker.service":SYSTEM}
BEFORE={
    "adapter_update.py": "2a1129835e8784e4f2c238425997d6bd0e440e28d2d3920c44aab843597859fb",
    "admin_tools.py": "9fd539ccbc3025d2d6246ccc671636748111c748264736fb761575478f27ccdf",
    "broker.py": "f2c478cbfae87a0a810f3ffd500de7cb8ef42303fd4cdc5c6cfc4fad9eb726de",
    "maintenance.sh": "fca9a87901957b3a1e0398b4bfdc0735f90b686753b62f87c0d4e9fcbda27d5b",
    "maintenance_v2.py": "f94daf94448689a76c39fc3cb73e29f213a978838cca00285123777c0e16adc1",
    "operations.py": "5b920bdc0daa7843663a6ea3b675b4193cb6817a04bb2db725b214a9c603f4a7",
    "policy.py": "ce843dd4c9e7e8fcad276999c3d93587a314c88753dba987290c37ea529680b0",
    "release_control.py": "29b8a03ea07b0155da4b976b1c4acbb33d7f045d557b4925e47d3172e6cfbb34",
    "release_selection.py": "588cb1eeed5e752c7e9950694f38f210d02677f9f21ee4c006683b0eef8b14eb",
    "server.py": "8e7a8a78d37cd298ff2ae1cecbe52161975e19bb8b5153d1ecfcd7ba23cb303f",
    "update_tools.py": "2dc9d65efbc95bddc56fc756e696335bcf7f4de25a629f54431e1a73bc1205fc"
}
AFTER={
    "adapter_update.py": "2a1129835e8784e4f2c238425997d6bd0e440e28d2d3920c44aab843597859fb",
    "admin_tools.py": "9fd539ccbc3025d2d6246ccc671636748111c748264736fb761575478f27ccdf",
    "backend-release.json": "abfe5497c390ebebb923e57a7afa7259a4d60aa284943ec1c1e82120c4fb248b",
    "broker.py": "79bcc4aec50e343872c8e00733a6c5ca78e66b7bbc2a6d78c020ddfa5921368c",
    "maintenance.sh": "fca9a87901957b3a1e0398b4bfdc0735f90b686753b62f87c0d4e9fcbda27d5b",
    "maintenance_v2.py": "f3828ce4ad756b96b1a12cac730ac0473dde505e067b1645c01e3c6fd269e9dd",
    "operations.py": "5b920bdc0daa7843663a6ea3b675b4193cb6817a04bb2db725b214a9c603f4a7",
    "patch_caddy.py": "5dd50246dfdf7d0da533b416ebbc6e66fe6b5ec0151f80dd71d771c0bc561e74",
    "patch_nginx.py": "4364fdb38f5ac69a43e5a5b366e71b19000647fa26b187b129f437336a78ee34",
    "policy.py": "ce843dd4c9e7e8fcad276999c3d93587a314c88753dba987290c37ea529680b0",
    "release_control.py": "aedf0fa6062d7814e08c4878366c1dcd861eb75db3e2c2c31251f5b36bd45ce4",
    "release_selection.py": "588cb1eeed5e752c7e9950694f38f210d02677f9f21ee4c006683b0eef8b14eb",
    "server.py": "8e7a8a78d37cd298ff2ae1cecbe52161975e19bb8b5153d1ecfcd7ba23cb303f",
    "test_adapter_update.py": "188ad5493e3c83fa257c47721662d801572eefaa80580731da5d496e18e72a00",
    "test_admin.py": "94da093d75be4b23609d471b7a440396cc019cd61091007eeaea949d5909d17b",
    "test_nginx.py": "1694720a0ef60840e07dfc63f5e2f8e0d4c4b82c2e6da5194679166d5d1d641e",
    "test_policy.py": "d059a9043fcd44d0606a9bf952dbfdee7190aa02c7d9c4e3e9f510c9fbac301a",
    "test_release_control.py": "7ec869f58759164dbe81a9b80a9e28e11479e4ed02107a9667c655122da29867",
    "test_server.py": "0794de12bc3cd6d8bfde7ee409d65b62982a84413f74c9636454398915486aa6",
    "update_tools.py": "2dc9d65efbc95bddc56fc756e696335bcf7f4de25a629f54431e1a73bc1205fc",
    "restore_rehearsal.payload": "50065bd66fa91128d087c23b097f95af7f4392504fd37cfb5289ed93fcd32752",
    "avc-reviewed-restore-rehearsal.service": "9f444d0a2811b887677cc084546292ea56b8a7e901e05e4c2e1a2aaea0013c85",
    "test_restore_integration.py": "5029e5c1af797ef112c1e491ab93b4a63049ff3783f34c4b3a7f6f355db1b5cd"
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
    check(run("systemctl","show","ai-video-worker.service","-p","ActiveState","--value") in ("inactive","failed"),"Worker active")
    for role in ROLES:
        _,unit=role_assets(role)
        if (SYSTEM/unit).exists():check(run("systemctl","show",unit,"-p","ActiveState","--value") in ("inactive","failed"),"Reviewed role active "+role)
    for unit in ("avc-admin-restart","avc-admin-backup","avc-admin-deploy","avc-admin-rollback",
                 "avc-mcp-adapter-update","avc-mcp-adapter-recover"):
        check(run("systemctl","show",unit+".service","-p","ActiveState","--value") in ("inactive","failed"),"Unit busy "+unit)
    for name in ("pending.json","pending-selection.json","adapter-update/pending.json","reviewed-pending.json"):
        p=STATE/name
        if p.exists():
            check(not p.is_symlink() and p.stat().st_size<=20000,"Invalid ticket")
            check(json.loads(p.read_bytes())["expires"]<time.time(),"Wait for pending approval to expire")
    for role in ROLES:
        p=STATE/("review-approved-"+role+".json")
        if os.path.lexists(p):
            st=p.lstat()
            check(stat.S_ISREG(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022 and st.st_size<=8192,"Invalid staged approval")
            record=json.loads(p.read_bytes())
            check(type(record.get("expires")) is int,"Invalid approval expiry")
            check(record["expires"]<time.time() or ("boot_id" in record and record["boot_id"]!=Path("/proc/sys/kernel/random/boot_id").read_text().strip()),"Staged reviewed approval "+role)
            # Do not mutate approval state during preflight. Stale records cannot
            # execute and are cleared under the ticket lock during recovery.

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
        urllib.request.Request(url,headers={"User-Agent":"AVC-complement"}),timeout=20) as response:
        raw=response.read(262145)
    check(0<len(raw)<=262144,"Invalid response size")
    return raw
def ci():
    url=f"https://api.github.com/repos/{REPO}/actions/runs/{RUN_ID}"
    r=json.loads(get(url))
    check(r["id"]==RUN_ID and r["head_sha"]==REV and r["head_branch"]=="infra/avc-complement-restore-20261218" and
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
        "test_release_control","test_admin","test_policy","test_server","test_nginx","test_review_parameters","test_complement_roles","test_reviewed_payloads","test_render_actions","test_android_signing"],check=True,cwd=d,env=ENV,timeout=100)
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
def journal():
    return BACKUPS/("complement-"+REV)
def preflight():
    for d in (DEST,STATE,STATE/"adapter-update",BACKUPS,SYSTEM,TRUST,TRUST.parent):safe(d)
    verify(DEST,BEFORE);verify(SYSTEM,UNITS)
    require_complete()
    check(not os.path.lexists(journal()),"Complement journal exists; recovery required")
    check(not any((TRUST/(role+".json")).exists() for role in ROLES),"Unexpected reviewed role; independent review required")
    for name,root in EXTRA.items():check(not os.path.lexists(root/name),"Unexpected auxiliary asset "+name)
    for role in ROLES:
        payload,unit=role_assets(role)
        check(not any(os.path.lexists(p) for p in (TRUST/(role+".json"),TRUST/payload,SYSTEM/unit,SYSTEM/(unit+".d"))),"Unexpected reviewed role asset "+role)
    check(Path("/usr/lib/postgresql/14/bin/initdb").is_file(),"PostgreSQL 14 binaries unavailable")
    idle();ready()
def account_for(name):
    try:u=pwd.getpwnam(name)
    except KeyError:
        run("/usr/sbin/useradd","--system","--user-group","--no-create-home","--home-dir","/nonexistent","--shell","/usr/sbin/nologin",name)
        u=pwd.getpwnam(name)
    check(0<u.pw_uid<1000 and u.pw_shell=="/usr/sbin/nologin" and u.pw_dir=="/nonexistent" and set(os.getgrouplist(name,u.pw_gid))=={u.pw_gid},"Unsafe rehearsal user")
def account():
    for name in (USER,"avc-sign","avc-verify"):account_for(name)

def initialize_data():
    # No adoption or permission widening on existing directories.
    api=pwd.getpwnam("ai-video")
    def directory(p,uid,gid,mode):
        if not os.path.lexists(p):
            p.mkdir(mode=0o700);os.chown(p,uid,gid);p.chmod(mode);sync(p.parent)
        st=p.lstat()
        check(p.resolve()==p and stat.S_ISDIR(st.st_mode) and (st.st_uid,st.st_gid,stat.S_IMODE(st.st_mode))==(uid,gid,mode),"Unexpected data directory "+str(p))
    root=Path("/var/lib/ai-video-creator")
    directory(root,0,0,0o755)
    directory(root/"artifacts",0,api.pw_gid,0o750)
    directory(root/"artifacts/incoming",0,0,0o700)
    directory(root/"render",api.pw_uid,api.pw_gid,0o700)
    directory(root/"project-config",0,0,0o755)
    for n in ("incoming","history"):directory(root/"project-config"/n,0,0,0o700)
    worker=Path("/opt/avc-render")
    directory(worker,0,0,0o755);directory(worker/"releases",0,0,0o755)
    for p,raw in ((worker/"selection.json",b'{"current":null,"previous":null}'),
                  (root/"project-config/render-policy.json",b'{"profiles":["economy-720"]}')):
        if not os.path.lexists(p):
            fd=os.open(p,os.O_WRONLY|os.O_EXCL|os.O_CREAT|os.O_NOFOLLOW,0o644)
            with os.fdopen(fd,"wb") as f:f.write(raw);f.flush();os.fchmod(f.fileno(),0o644);os.fsync(f.fileno())
            sync(p.parent)
        check(p.is_file() and not p.is_symlink() and p.stat().st_uid==0 and not p.stat().st_mode&0o022,"Unexpected data config")

def manifest(role):
    payload,unit=role_assets(role)
    return {"role":role,"revision":REV,"unit_sha256":AFTER[unit],"artifact_sha256":AFTER[payload],"expires":int(time.time())+30*86400}
def write_manifest(d,role):
    p=d/(role+".json")
    p.write_text(json.dumps(manifest(role),sort_keys=True)+"\n");p.chmod(0o600)
    replace(p,TRUST/p.name)
def check_new(path,expected=None,role=None):
    if not os.path.lexists(path):return
    st=path.lstat()
    check(stat.S_ISREG(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022,"Unsafe recovery target")
    if expected:check(sha(path.read_bytes())==expected,"Recovery target changed")
    else:
        m=json.loads(path.read_bytes())
        check(role in ROLES and set(m)==set(manifest(role)) and all(m[k]==v for k,v in manifest(role).items() if k!="expires"),"Manifest changed")
    return True
def remove_new(path,expected=None,role=None):
    if check_new(path,expected,role):path.unlink();sync(path.parent)
def recover(backup):
    safe(backup)
    marker=backup/"PREPARED"
    if not os.path.lexists(marker):
        # No live mutation can precede the durable marker. Verify rather than
        # attempting restoration with a partial backup.
        verify(DEST,BEFORE)
        for name,root in EXTRA.items():check(not os.path.lexists(root/name),"Unmarked auxiliary file")
        for role in ROLES:
            payload,unit=role_assets(role)
            check(not any(os.path.lexists(p) for p in (TRUST/(role+".json"),TRUST/payload,SYSTEM/unit)),"Unmarked transaction changed host")
        log(backup,"ABORTED_BEFORE_PREPARED")
        return
    check(not marker.is_symlink() and marker.read_text()==REV+"\n","Invalid transaction marker")
    restore(backup)

def restore(backup):
    safe(backup);verify(backup,{n:BEFORE[n] for n in CHANGES})
    # Do not overwrite a third-party edit in an interrupted transaction.
    for n in CHANGES:
        p=DEST/n
        check(not p.is_symlink() and sha(p.read_bytes()) in (BEFORE[n],AFTER[n]),"Recovery source changed")
    # Check the complete rollback set before changing any file or stopping MCP.
    for name,root in EXTRA.items():check_new(root/name,AFTER[name])
    for role in ROLES:
        payload,unit=role_assets(role)
        check_new(TRUST/(role+".json"),role=role)
        check_new(TRUST/payload,AFTER[payload])
        check_new(SYSTEM/unit,AFTER[unit])
    run("systemctl","stop",MCP,SOCK)
    for role in ROLES:
        payload,unit=role_assets(role)
        remove_new(TRUST/(role+".json"),role=role)
        remove_new(TRUST/payload,AFTER[payload])
        remove_new(SYSTEM/unit,AFTER[unit])
    for name,root in EXTRA.items():remove_new(root/name,AFTER[name])
    for n in CHANGES:replace(backup/n,DEST/n)
    verify(DEST,BEFORE)
    run("systemctl","daemon-reload")
    run("systemctl","start",SOCK,MCP)
    ready();log(backup,"ROLLED_BACK")
def apply(d,backup):
    require_complete()
    for n in CHANGES:replace(DEST/n,backup/n)
    verify(backup,{n:BEFORE[n] for n in CHANGES})
    marker=backup/"PREPARED"
    with marker.open("xb") as f:
        f.write((REV+"\n").encode());f.flush();os.fsync(f.fileno())
    sync(backup)
    log(backup,"PREPARED")
    try:
        run("systemctl","stop",MCP,SOCK)
        idle();verify(DEST,BEFORE)
        account()
        initialize_data()
        for name,root in EXTRA.items():replace(d/name,root/name)
        for n in CHANGES:replace(d/n,DEST/n)
        for role in ROLES:
            payload,unit=role_assets(role)
            (d/payload).chmod(0o600)
            replace(d/payload,TRUST/payload)
            replace(d/unit,SYSTEM/unit)
        verify(DEST,{**BEFORE,**{n:AFTER[n] for n in CHANGES}})
        for role in ROLES:
            payload,unit=role_assets(role)
            verify(TRUST,{payload:AFTER[payload]});verify(SYSTEM,{unit:AFTER[unit]})
        run("systemctl","daemon-reload")
        for role in ROLES:
            _,unit=role_assets(role)
            state=dict(x.split("=",1) for x in run("systemctl","show",unit,"--property=FragmentPath,DropInPaths,NeedDaemonReload,Type,LoadState").splitlines() if "=" in x)
            check(state=={"FragmentPath":str(SYSTEM/unit),"DropInPaths":"","NeedDaemonReload":"no","Type":"oneshot","LoadState":"loaded"},"Unexpected unit state "+role)
        verify(DEST,{"worker-launch.py":AFTER["worker-launch.py"]});verify(SYSTEM,{"ai-video-worker.service":AFTER["ai-video-worker.service"]})
        for role in ROLES:write_manifest(d,role)
        run("systemctl","start",SOCK,MCP)
        ready();log(backup,"APPLIED")
    except BaseException:
        for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):signal.signal(sig,signal.SIG_IGN)
        try:restore(backup)
        except BaseException:log(backup,"RECOVERY_REQUIRED");raise
        raise
def main():
    os.umask(0o077)
    check(os.geteuid()==0 and platform.node()==HOST and platform.machine()=="x86_64" and sys.stdin.isatty() and sys.argv[1:] in ([],["--recover"]),"Invalid host or session")
    check('VERSION_ID="22.04"' in Path("/etc/os-release").read_text(),"Unexpected OS")
    for d in (DEST,STATE,STATE/"adapter-update",BACKUPS,SYSTEM,TRUST,TRUST.parent):safe(d)
    require_complete()
    if sys.argv[1:]==["--recover"]:
        check(input("Digite RECUPERAR-AVC-COMPLEMENTO após revisão independente: ")=="RECUPERAR-AVC-COMPLEMENTO","Cancelled")
        for p in (Path("/run/lock/ai-video-ops.lock"),STATE/"ticket.lock",STATE/"adapter-update/lock"):lock(p)
        idle();recover(journal());return
    preflight();ci()
    with tempfile.TemporaryDirectory(prefix="avc-complement-",dir="/var/tmp") as tmp:
        d=Path(tmp);stage(d)
        print("Complement",REV,"CI",RUN_ID,"Roles:",", ".join(ROLES),"No role executed during installation")
        check(input("Após revisão independente digite INSTALAR-AVC-COMPLEMENTO: ")=="INSTALAR-AVC-COMPLEMENTO","Cancelled")
        for p in (Path("/run/lock/ai-video-ops.lock"),STATE/"ticket.lock",STATE/"adapter-update/lock"):lock(p)
        preflight();verify(d,AFTER)
        backup=journal();backup.mkdir(mode=0o700);sync(BACKUPS)
        def interrupted(*args):raise InterruptedError()
        for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):signal.signal(sig,interrupted)
        apply(d,backup)
        print("PASS: verify MCP hashes, reviewed inventory and health; rehearsal requires its own confirmation.")
if __name__=="__main__":main()

