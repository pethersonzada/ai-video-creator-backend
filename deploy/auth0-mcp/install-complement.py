#!/usr/bin/python3
"""One-time independent operator-reviewed complement. Never run through MCP."""
import fcntl, hashlib, json, os, platform, pwd, grp, shutil, signal, stat, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
REV="d1365f851eae91835078c098d53c52b7b07eef90"
RUN_ID=50428702855
WORKFLOW=".github/workflows/avc-complement-restore.yml"
WORKFLOW_SHA="3c86b5f559e01a87b77d1525c3466e303dc2b997c069f7cdaaa785dd75c8b59c"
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
GUARD=TRUST.parent/"complement-recovery"
GUARD_ASSETS=("complement_recovery.py","avc-complement-recovery.service","complement-recovery.conf")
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
    "ai-video-worker.service": "723b0552b145eb0dbd2fd1877741d59e8b38d5d3402ea3e23e040966416ea8c5",
    "avc-reviewed-job-cancel.service": "f637f300e0aec50a346484cc061193a10919671276d67d43d94bca68b0d43b3c",
    "avc-reviewed-job-generate.service": "a3f889511fec2ca0ccc255283b52445bc2be94314847524566072648c076174b",
    "avc-reviewed-job-resume.service": "1798b8ad275abc6c0686035edc23b2a3dea015b671ad51a4817a42ccdb2f92ea",
    "avc-reviewed-migration.service": "6a7fdaa5b17e83f8283dd51c0adc984b8bf481f972f18a2e27296f5cb2ee6311",
    "avc-reviewed-package-upgrade.service": "0a0f1eb9cb317918302dd8eaab0fc2f5ed6313d558fc8f616bf2742efa996800",
    "avc-reviewed-project-apply.service": "388d79d22bd1aeec9359ae5b5804d3a1c4182131a4bff44d57a0732a95cdc6b7",
    "avc-reviewed-project-restore.service": "5d25ef839349bd5e9258e5b5444417c4776576532fd570b59e7225a29b6b3ad9",
    "avc-reviewed-publish-android.service": "ac4b948f880d2af9e7efde2ebe908ba5d9e25f69d084fd76e7820b6d418f47bc",
    "avc-reviewed-restore-rehearsal.service": "9f444d0a2811b887677cc084546292ea56b8a7e901e05e4c2e1a2aaea0013c85",
    "avc-reviewed-worker-release.service": "98ee40d9de79386837d7f553f07a3c51ecef4469cb0e78e61439fed1006d7e13",
    "avc-reviewed-worker-restart.service": "32a35d202fc3f641630f389b659f57d30eacbf21a1ba6f1bdf24bbb0118ca895",
    "avc-reviewed-worker-revert.service": "336b9721cbf6cb41fe0122c2948cf63392a0faf59a329731ef7ec6b75bd99e6d",
    "avc-reviewed-worker-start.service": "63a9a10ddf981f29cb5b0d521da80af9c474da7da1498ce6af222f50854c5846",
    "avc-reviewed-worker-stop.service": "4dbb119ebeb09a682181b87b29b1041cc875d63aecea01ba0a8852ebf8da5563",
    "backend-release.json": "abfe5497c390ebebb923e57a7afa7259a4d60aa284943ec1c1e82120c4fb248b",
    "broker.py": "90ca9237ff4c6fd6be68025ca0bac38cf509907658a83dd153327eb736ab9a26",
    "complement_roles.py": "e0817c5e2c14bb6b90fd5d93d00044d8f6ced6dd55158223f40b3bc3f840ce5b",
    "install-v2.py": "61361eef39d0b6b03bbfb4b3eab3d9dbfd555f580c8a758471985b3acbeee949",
    "job_cancel.payload": "21a0a679e6c0f65d41068a6b14fde5bfe5f3101f55c236608306da2a21370c18",
    "job_generate.payload": "4e17972986cff40cd5ab39dd6f2b2cb28a946ccd905c46b1c9e4ac4ac056cdf5",
    "job_resume.payload": "45e47a4de126ab18cdcf98243e632f89d8dc73b6f892e3bbedf96184f8ec441a",
    "maintenance.sh": "fca9a87901957b3a1e0398b4bfdc0735f90b686753b62f87c0d4e9fcbda27d5b",
    "maintenance_v2.py": "659211836853101cef8e7245670adb89c520da9b8b8f44dc283d1f55c43d0c69",
    "migration.payload": "5293cd62919ae97ae908f59df6d31d1e495a5d2c9ef26084f08c51d1c69700d5",
    "operations.py": "5b920bdc0daa7843663a6ea3b675b4193cb6817a04bb2db725b214a9c603f4a7",
    "package_upgrade.payload": "cc88b30fdaf02f6ba6e0e458b660097236ce60bd896ba0b7514ec42afe936126",
    "patch_caddy.py": "5dd50246dfdf7d0da533b416ebbc6e66fe6b5ec0151f80dd71d771c0bc561e74",
    "patch_nginx.py": "4364fdb38f5ac69a43e5a5b366e71b19000647fa26b187b129f437336a78ee34",
    "policy.py": "ce843dd4c9e7e8fcad276999c3d93587a314c88753dba987290c37ea529680b0",
    "project_apply.payload": "0c5e0a30f42f7ef932ae6c30d503e29cc7df816694f6fe167fbcc11f7e82c340",
    "project_restore.payload": "8d316ba1b3afc4a5109e992da174c9d0a39f88dea3ac5482b867aaf72fb17a0e",
    "publish_android.payload": "442c4dd1fab0ad80d69dca65d02ba3429bcbcfb48b58f2e882f0297df59d9db0",
    "release_control.py": "aedf0fa6062d7814e08c4878366c1dcd861eb75db3e2c2c31251f5b36bd45ce4",
    "release_selection.py": "588cb1eeed5e752c7e9950694f38f210d02677f9f21ee4c006683b0eef8b14eb",
    "render_action_body.py": "c0dabda7cbbb100ca571722f647629d85120b8b20eeee95007c17d954166f35c",
    "render_action_wrapper.py": "0b760f4da6f91aaa0495c64c552f089e6792ea63eff75b221056dcbff1ff2064",
    "requirements.txt": "5d819d405e3c47921e85e6890fcd921d8aca8104c4528e423c847f5081508096",
    "restore_rehearsal.payload": "50065bd66fa91128d087c23b097f95af7f4392504fd37cfb5289ed93fcd32752",
    "reviewed_assets_body.py": "232ff94d38fdbfcb02db6a114f87ad63359144e006811c574de600e544da9c6d",
    "server.py": "8e7a8a78d37cd298ff2ae1cecbe52161975e19bb8b5153d1ecfcd7ba23cb303f",
    "test-migration-fixture.sql": "b3d70bf1653abf02c040ea7f5ef2a7bde17936de8e764234227108d0521a457b",
    "test_adapter_update.py": "188ad5493e3c83fa257c47721662d801572eefaa80580731da5d496e18e72a00",
    "test_admin.py": "94da093d75be4b23609d471b7a440396cc019cd61091007eeaea949d5909d17b",
    "test_android_signing.py": "176ebcf43c73f272c0c6e5c7b275cb1d6741f224df4fbcf5d01e58030defd02a",
    "test_bootstrap_v2.py": "f5c4d37fb55f98d2d76c51acf520b09825dee3981055d744c52df1095e98dedf",
    "test_complement_roles.py": "ff19b98f417a1f4dc35fd4c5ef937dfcbe898c97b57a0a9f77a787ad3d58eb15",
    "test_new_reviewed_assets.py": "170462a2634901925d78bd116efe3764df8a1caf14a95c0d9b875dadb7e50367",
    "test_nginx.py": "1694720a0ef60840e07dfc63f5e2f8e0d4c4b82c2e6da5194679166d5d1d641e",
    "test_policy.py": "d059a9043fcd44d0606a9bf952dbfdee7190aa02c7d9c4e3e9f510c9fbac301a",
    "test_release_control.py": "7ec869f58759164dbe81a9b80a9e28e11479e4ed02107a9667c655122da29867",
    "test_render_actions.py": "c547a32a224394fe17b9795a1544816b30c329e59cc7c776e24e4e3be4c6eadd",
    "test_restore_integration.py": "5029e5c1af797ef112c1e491ab93b4a63049ff3783f34c4b3a7f6f355db1b5cd",
    "test_review_parameters.py": "3c3f6a0321a02df3f8203349895724650e1f271dc322e67810789028baacfcbb",
    "test_reviewed_payloads.py": "a2213c33cbec0408427d41062e53020e2901c6fb45015097908d88f5396e056c",
    "test_server.py": "0794de12bc3cd6d8bfde7ee409d65b62982a84413f74c9636454398915486aa6",
    "update_tools.py": "2d826906a57d281fd7ba7606b67e64525d2f3b1e03f5a4772ad9d457a9948c3d",
    "worker-launch.py": "c3dfc1c101b6a7c8af2ad5dfc1266d0e569bb89c2f0ce2a931db72dc5a625713",
    "worker_release.payload": "295026069987c0efb8c6f870c6e6b1594703a8fe23380838de3d59b3325af6b4",
    "worker_restart.payload": "9cf1b8319d27a69a5d60e8269377342266121ef6846f33c3d10e8a25ece33419",
    "worker_revert.payload": "5469bf5d993c015c4af03b788c16c361fbf3f03eeff9a5131c71a02358532eb9",
    "worker_start.payload": "26aea0e36f8c8093db126fd3850e3d1cc5c3c6bb95cfbf5db89b4de99dc60360",
    "worker_stop.payload": "517322b1a187b01a0daa7b67e132c47e9e28b00a7412b303c85981403c3ada40"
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
            # Do not mutate approval state during preflight. Boot-bound stale
            # records cannot execute; a fresh dispatch replaces them.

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
        "test_release_control","test_admin","test_policy","test_server","test_nginx","test_review_parameters","test_complement_roles","test_reviewed_payloads","test_render_actions","test_android_signing","test_new_reviewed_assets","test_bootstrap_v2"],check=True,cwd=d,env=ENV,timeout=100)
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
def durable_marker(backup,name,text):
    fd,tmp=tempfile.mkstemp(dir=backup)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write((text+"\n").encode());f.flush();os.fsync(f.fileno())
        os.replace(tmp,backup/name);sync(backup)
    finally:Path(tmp).unlink(missing_ok=True)

def guard_plan():
    names=set(CHANGES)|set(EXTRA)|{n for role in ROLES for n in role_assets(role)}
    return {"revision":REV,"before":BEFORE,"after":{n:AFTER[n] for n in names}}

def guard_paths():
    return [SYSTEM/"avc-complement-recovery.service",GUARD,*(SYSTEM/(u+".d")/"90-avc-complement-recovery.conf" for u in (MCP,SOCK))]

def install_guard(d):
    for name in GUARD_ASSETS:check(name in AFTER and len(AFTER[name])==64,"Incomplete recovery asset: "+name)
    # The independent guard and its plan must be durable before PREPARED.
    # No changes to the underlying V2 unit files; only two fixed drop-ins.
    check(not any(os.path.lexists(p) for p in guard_paths()),"Existing recovery guard requires independent review")
    GUARD.mkdir(mode=0o700);sync(GUARD.parent)
    replace(d/"complement_recovery.py",GUARD/"complement_recovery.py")
    plan=d/"guard-plan.json";plan.write_text(json.dumps(guard_plan(),sort_keys=True));plan.chmod(0o600)
    replace(plan,GUARD/"plan.json")
    replace(d/"avc-complement-recovery.service",SYSTEM/"avc-complement-recovery.service")
    for u in (MCP,SOCK):
        folder=SYSTEM/(u+".d")
        if not folder.exists():folder.mkdir(mode=0o755);sync(SYSTEM)
        safe(folder)
        replace(d/"complement-recovery.conf",folder/"90-avc-complement-recovery.conf")
    run("systemctl","daemon-reload")
    for u in (MCP,SOCK):
        fields=dict(x.split("=",1) for x in run("systemctl","show",u,"--property=Requires,After").splitlines() if "=" in x)
        check(all("avc-complement-recovery.service" in fields.get(k,"").split() for k in ("Requires","After")),"Recovery guard not loaded")
    verify(GUARD,{"complement_recovery.py":AFTER["complement_recovery.py"]})

def preflight():
    for d in (DEST,STATE,STATE/"adapter-update",BACKUPS,SYSTEM,TRUST,TRUST.parent):safe(d)
    verify(DEST,BEFORE);verify(SYSTEM,UNITS)
    require_complete()
    check(not os.path.lexists(journal()),"Complement journal exists; recovery required")
    check(not any(os.path.lexists(p) for p in guard_paths()),"Recovery guard already exists; independent review required")
    check(not any(p.name!="renderer-packages.json" for p in TRUST.glob("*.json")),"Unexpected reviewed role; independent review required")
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
    durable_marker(backup,"ROLLED_BACK",REV)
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
        durable_marker(backup,"START_ALLOWED",Path("/proc/sys/kernel/random/boot_id").read_text().strip())
        run("systemctl","start",SOCK,MCP)
        ready();durable_marker(backup,"COMMITTED",REV);log(backup,"APPLIED")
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
        install_guard(d)
        backup=journal();backup.mkdir(mode=0o700);sync(BACKUPS)
        def interrupted(*args):raise InterruptedError()
        for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):signal.signal(sig,interrupted)
        apply(d,backup)
        print("PASS: verify MCP hashes, reviewed inventory and health; rehearsal requires its own confirmation.")
if __name__=="__main__":main()

