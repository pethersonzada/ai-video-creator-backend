"""Fixed, bounded AVC diagnostics. No caller-provided commands, paths, SQL or URLs."""
import hashlib, json, os, re, socket, ssl, time, uuid
from pathlib import Path
import release_control as release

HOST = "137-131-243-114.sslip.io"
CONTROL = Path("/var/lib/avc-admin-control")
WORKER = "ai-video-worker.service"
QUERIES = {
    "database_inventory": """SELECT coalesce(json_agg(t),'[]') FROM
      (SELECT n.nspname AS schema,c.relname AS name,c.relkind AS kind,
       pg_relation_size(c.oid) AS bytes FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
       WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname <> 'information_schema'
       AND c.relkind IN ('r','i','p','m','v') AND c.relname ~ '^[a-zA-Z_][a-zA-Z_0-9]*$'
       AND n.nspname ~ '^[a-zA-Z_][a-zA-Z_0-9]*$' ORDER BY 1,2 LIMIT 150) t""",
    "database_locks": """SELECT coalesce(json_agg(t),'[]') FROM
      (SELECT locktype,mode,granted,count(*) AS total FROM pg_locks
       WHERE database=(SELECT oid FROM pg_database WHERE datname=current_database())
       GROUP BY 1,2,3 LIMIT 100) t""",
    "database_metrics": """SELECT json_build_object('commits',xact_commit,'rollbacks',xact_rollback,
       'deadlocks',deadlocks,'temp_bytes',temp_bytes,'reads',blks_read,'hits',blks_hit,
       'blocked',(SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()
       AND cardinality(pg_blocking_pids(pid))>0),
       'invalid_indexes',(SELECT count(*) FROM pg_index WHERE NOT indisvalid),
       'unvalidated_constraints',(SELECT count(*) FROM pg_constraint WHERE NOT convalidated))
       FROM pg_stat_database WHERE datname=current_database()""",
    "job_progress": """SELECT coalesce(json_agg(t),'[]') FROM
       (SELECT CASE WHEN status IN ('running','queued','cancel_requested','cancelled','interrupted','failed','succeeded')
       THEN status ELSE 'other' END AS state,attempt,extract(epoch from updated_at)::bigint AS updated
       FROM video_jobs ORDER BY updated_at DESC LIMIT 30) t"""
}
SCOPES = {k:"infra:database" for k in QUERIES}
SCOPES.update(process_summary="infra:system",memory_pressure="infra:system",
    timer_inventory="infra:services",worker_inventory="infra:services",package_candidates="infra:packages",
    connection_summary="infra:network",dns_status="infra:network",certificate_status="infra:network",
    firewall_status="infra:security",caddy_status="infra:services",source_inventory="infra:files",
    deployment_history="infra:deploy",adapter_history="infra:system",incident_summary="infra:security",
    export_inventory="infra:files",artifact_inventory="infra:files")

def inventory(root, suffixes):
    if not root.is_dir() or root.resolve()!=root:
        return {"available":False}
    items=[]
    with os.scandir(root) as entries:
        for idx,e in enumerate(entries):
            if idx>=512 or len(items)>=80:break
            if not e.is_file(follow_symlinks=False) or not e.name.endswith(suffixes):continue
            st=e.stat(follow_symlinks=False)
            items.append({"id":hashlib.sha256(e.name.encode()).hexdigest()[:24],
                "format":Path(e.name).suffix,"bytes":st.st_size,"mtime":int(st.st_mtime)})
    return {"available":True,"files":items,"bounded":True}

def read(op,run,db,unit):
    if op=="reviewed_results":return reviewed_results(unit)
    if op=="reviewed_inventory":
        return {"roles":{r:{"manifest_present":(TRUST/(r+".json")).is_file(),"scope":"infra:"+scope}
            for r,scope in ROLES.items()},"presence_is_not_approval":True}
    if op in QUERIES:return {"rows":db(QUERIES[op])}
    if op=="process_summary":
        rows=[]
        for line in run("/usr/bin/ps","-eo","pid=,rss=,pcpu=,comm=","--sort=-rss").splitlines()[:20]:
            pid,rss,cpu,name=line.split(None,3)
            rows.append(dict(pid=int(pid),rss_kib=int(rss),cpu=float(cpu),
                process=name if name in {"python","python3","uvicorn","postgres","caddy","systemd","ffmpeg","node","java","nginx"} else "other"))
        return {"top_by_rss":rows}
    if op=="memory_pressure":
        return {"meminfo_kib":{k:int(v.split()[0]) for k,v in (x.split(":",1) for x in Path("/proc/meminfo").read_text().splitlines())
           if k in {"MemFree","MemAvailable","SwapFree","SwapTotal","Cached","Dirty","Slab","MemTotal"}},
           "psi":Path("/proc/pressure/memory").read_text()[:512]}
    if op=="timer_inventory":
        raw=run("/usr/bin/systemctl","list-units","--type=timer","--all","--no-legend","--no-pager","--plain")
        return {"timers":[x.split()[:4] for x in raw.splitlines() if re.match(r"^(?:avc-|ai-video-|apt-daily|systemd-)[a-z0-9.-]+[.]timer ",x)][:40]}
    if op=="worker_inventory":return {"worker":unit(WORKER),"api":unit("ai-video-creator.service")}
    if op=="package_candidates":
        raw=run("/usr/bin/apt-cache","policy","caddy","postgresql-14","python3","openssl","ffmpeg","git")
        return {"cached_policy":[x.strip() for x in raw.splitlines() if re.fullmatch(r"(?:[a-z0-9-]+:|  (?:Installed|Candidate): [A-Za-z0-9.()+:~_-]+)",x)]}
    if op=="connection_summary":
        counts={}
        for line in run("/usr/bin/ss","-Htan").splitlines():
            state=line.split()[0]
            if re.fullmatch("[A-Z0-9-]{1,20}",state):counts[state]=counts.get(state,0)+1
        return {"tcp_states":counts}
    if op=="dns_status":
        return {"expected_ipv4":any(x[4][0]=="137.131.243.114" for x in socket.getaddrinfo(HOST,443,socket.AF_INET))}
    if op=="certificate_status":
        with socket.create_connection(("127.0.0.1",443),timeout=3) as s:
            with ssl.create_default_context().wrap_socket(s,server_hostname=HOST) as tls:
                return {"verified":True,"expires":tls.getpeercert()["notAfter"],"protocol":tls.version(),
                   "sha256":hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()}
    if op=="firewall_status":
        raw=run("/usr/sbin/ufw","status","numbered")
        return {"active":raw.startswith("Status: active"),"rules":[list(m.groups()) for m in
            re.finditer(r"(?m)^\[\s*(\d+)\]\s+(\d{1,5}(?:/tcp|/udp)?)\s+(ALLOW|DENY|REJECT|LIMIT)\s+(IN|OUT)",raw)][:100],"addresses_omitted":True}
    if op=="caddy_status":
        result={"service":unit("caddy.service")}
        try:
            run("/usr/sbin/runuser","-u","caddy","--","/usr/bin/caddy","validate","--config","/etc/caddy/Caddyfile","--adapter","caddyfile")
            result["validation"]="ok"
        except Exception:result["validation"]="unavailable_or_invalid"
        return result
    if op=="source_inventory":
        root=release.current_dir()
        return {"files":{n:release.digest(release.secure_read(root/n)) for n in sorted(release.ALLOWED)}}
    if op=="deployment_history":
        return {"releases":[{"revision":d.name[12:],"completed":(d/"completed").is_file(),"rolled_back":(d/"rolled-back").is_file()}
          for d in sorted(release.BACKUPS.glob("mcp-release-*")) if not d.is_symlink() and re.fullmatch("mcp-release-[a-f0-9]{40}",d.name)][-40:]}
    if op=="adapter_history":
        p=CONTROL/"adapter-update"/"history.json"
        return {"events":json.loads(release.secure_read(p,60000)) if p.exists() else []}
    if op=="incident_summary":
        events=[]
        for service in ("avc-mcp-adapter-update","avc-admin-deploy","avc-admin-backup","avc-admin-rollback","avc-auth0-mcp"):
            raw=run("/usr/bin/journalctl","--no-pager","-u",service+".service","-n","40","-o","json","--output-fields=MESSAGE")
            for line in raw.splitlines():
                try:
                    item=json.loads(line);msg=item.get("MESSAGE")
                    if not isinstance(msg,str):continue
                    match=re.search(r"\b(PermissionError|FileExistsError|CalledProcessError|TimeoutExpired|MemoryError|RuntimeError|FileNotFoundError|oom-kill|exit-code|JSONDecodeError|ImportError|ModuleNotFoundError)\b",msg)
                    if match:events.append([service,int(item.get("__REALTIME_TIMESTAMP",0))//1000000,match[1]])
                except (TypeError,ValueError):continue
        return {"events":sorted(events,key=lambda x:x[1])[-40:]}
    if op=="export_inventory":return inventory(Path("/var/lib/ai-video-creator/exports"),(".mp4",".srt",".aac",".webm"))
    if op=="artifact_inventory":return inventory(Path("/var/lib/ai-video-creator/artifacts"),(".apk",".aab",".zip",".tar.gz"))
    raise ValueError("Unknown diagnostic")

# Local trust anchor. Only an independent administrator can install or revise these
# reviewed systemd units. The caller can only select a fixed role, never its payload.
ROLES={
 "worker_start":"services","worker_stop":"services","worker_restart":"services",
 "package_upgrade":"packages","backend_release":"deploy","backend_revert":"deploy",
 "worker_release":"deploy","worker_revert":"deploy","migration":"database",
 "restore_rehearsal":"restore","restore_production":"restore","publish_android":"deploy",
 "publish_web":"deploy","caddy_apply":"network","firewall_apply":"security",
 "job_generate":"services","job_cancel":"services","job_resume":"services",
 "project_apply":"files","project_restore":"files"
}
SCOPES["reviewed_inventory"]="infra:system"
SCOPES["reviewed_results"]="infra:system"
TRUST=Path("/etc/avc-auth0-mcp/reviewed")
# Parameterized roles use only fixed identifiers and a closed render profile.
# Application account authorization belongs to the independently configured
# payload; never accept a caller-selected account, URL, source path or command.
PARAMETER_ROLES = {"job_generate", "job_cancel", "job_resume", "publish_android", "worker_release", "worker_revert", "migration", "project_apply", "project_restore", "package_upgrade"}

def validate_parameters(role, parameters):
    if type(parameters) is not dict:
        raise ValueError("parameters")
    if role not in PARAMETER_ROLES:
        if parameters:
            raise ValueError("unexpected parameters")
        return {}
    keys = {
        "job_generate": {"job_id", "profile"},
        "job_cancel": {"job_id"},
        "job_resume": {"job_id"},
        "publish_android": {"artifact_sha256", "version_code"},
        "worker_release": {"revision", "manifest_sha256"},
        "worker_revert": {"revision", "manifest_sha256"},
        "migration": {"migration_id"},
        "package_upgrade": {"manifest_sha256"},
        "project_apply": {"before_sha256", "after_sha256"},
        "project_restore": {"before_sha256", "after_sha256"},
    }[role]
    if set(parameters) != keys:
        raise ValueError("parameter schema")
    out = dict(parameters)
    if "job_id" in keys:
        value = out["job_id"]
        if type(value) is not str or len(value) != 36:
            raise ValueError("job id")
        try:
            if str(uuid.UUID(value)) != value or uuid.UUID(value).int == 0:
                raise ValueError("job id")
        except (ValueError, AttributeError):
            raise ValueError("job id") from None
    if "profile" in keys and out["profile"] not in ("economy-720", "cinema-720"):
        raise ValueError("profile")
    if "artifact_sha256" in keys:
        if type(out["artifact_sha256"]) is not str or not re.fullmatch("[a-f0-9]{64}",out["artifact_sha256"]):
            raise ValueError("artifact hash")
        if type(out["version_code"]) is not int or not 1 <= out["version_code"] <= 2100000000:
            raise ValueError("version code")
    for key in keys & {"manifest_sha256", "before_sha256", "after_sha256"}:
        if type(out[key]) is not str or not re.fullmatch("[a-f0-9]{64}",out[key]):
            raise ValueError("hash")
    if "before_sha256" in keys and out["before_sha256"] == out["after_sha256"]:
        raise ValueError("identical hashes")
    if "revision" in keys and (type(out["revision"]) is not str or not re.fullmatch("[a-f0-9]{40}",out["revision"])):
        raise ValueError("revision")
    if "migration_id" in keys and out["migration_id"] != "008_task_recovery":
        raise ValueError("migration")
    return out

def boot_id():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()

def durable_unlink(path, missing_ok=False):
    path.unlink(missing_ok=missing_ok)
    import os
    fd=os.open(path.parent,os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)

def approved_path(role):
    if role not in PARAMETER_ROLES:
        raise ValueError("role")
    return CONTROL / ("review-approved-" + role + ".json")

def stage_parameters(role, record):
    dest = approved_path(role)
    if os.path.lexists(dest):
        old = json.loads(release.secure_read(dest,8192))
        if old.get("boot_id")==boot_id() and (type(old.get("expires")) is not int or old["expires"] >= time.time()):
            raise ValueError("approval already staged")
        durable_unlink(dest)
    record={**record,"boot_id":boot_id()}
    release.atomic(dest,json.dumps(record,sort_keys=True,separators=(",",":")).encode())

def consume_parameters(role,run):
    # Called only by the root-owned reviewed payload, under the shared ops lock.
    dest = approved_path(role)
    record = json.loads(release.secure_read(dest,8192))
    # The unit is activating now, so it must verify immutable contents without
    # requiring an inactive state (the broker already checked it before start).
    current = plan(role,run,executing=True)
    if set(record) != {"plan","parameters","expires","boot_id"} or record["boot_id"]!=boot_id() or record["plan"] != current or type(record["expires"]) is not int or not time.time() < record["expires"] <= current["expires"]:
        raise ValueError("approval")
    parameters = validate_parameters(role,record["parameters"])
    durable_unlink(dest)
    return parameters

def plan(role,run,executing=False):
    if role not in ROLES:raise ValueError("role")
    name="avc-reviewed-"+role.replace("_","-")+".service"
    path=Path("/etc/systemd/system")/name
    if TRUST.resolve()!=TRUST or TRUST.stat().st_uid or TRUST.stat().st_mode&0o022:raise ValueError("trust")
    raw=release.secure_read(TRUST/(role+".json"),4096)
    p=json.loads(raw)
    if set(p)!={"role","revision","unit_sha256","artifact_sha256","expires"} or p["role"]!=role:raise ValueError("schema")
    if not re.fullmatch("[a-f0-9]{40}",p["revision"]) or type(p["expires"])!=int or p["expires"]<=time.time():raise ValueError("expired")
    for key in ("unit_sha256","artifact_sha256"):
        if not re.fullmatch("[a-f0-9]{64}",p[key]):raise ValueError("hash")
    if release.digest(release.secure_read(path,16384))!=p["unit_sha256"]:raise ValueError("unit")
    payload=TRUST/(role+".payload")
    with payload.open("rb") as f:
        import stat
        st=os.fstat(f.fileno())
        if payload.is_symlink() or st.st_uid or st.st_mode&0o022 or not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=33554432:raise ValueError("payload")
        h=hashlib.sha256()
        for chunk in iter(lambda:f.read(262144),b""):h.update(chunk)
        if h.hexdigest()!=p["artifact_sha256"]:raise ValueError("artifact")
    fields=run("/usr/bin/systemctl","show",name,"--property=FragmentPath,DropInPaths,NeedDaemonReload,ActiveState,Type,LoadState")
    d=dict(line.split("=",1) for line in fields.splitlines() if "=" in line)
    if d.get("ActiveState") not in (("activating",) if executing else ("inactive","failed")) or any(d.get(k)!=v for k,v in
        {"LoadState":"loaded","Type":"oneshot","FragmentPath":str(path),"DropInPaths":"","NeedDaemonReload":"no"}.items()):raise ValueError("unit state")
    return {**p,"unit":name,"plan_sha256":release.digest(raw)}
def reviewed(req,scopes,run):
    import fcntl,secrets
    role=req["operation"]
    if role not in ROLES or not {"infra:read","infra:"+ROLES[role]}<=scopes:raise ValueError("scope")
    preparing=req["kind"]=="review_prepare"
    allowed={"kind","operation","token"} if preparing else {"kind","operation","token","confirmation"}
    if set(req)!=allowed and not (preparing and set(req)==allowed|{"parameters"}):raise ValueError("request")
    parameters=validate_parameters(role,req.get("parameters",{})) if preparing else None
    with (CONTROL/"ticket.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        p=plan(role,run)
        ticket=CONTROL/"reviewed-pending.json"
        if preparing:
            token="CONFIRM "+role+" "+secrets.token_hex(16)
            record={"plan":p,"confirmation":token,"expires":min(int(time.time())+300,p["expires"]),"parameters":parameters,"boot_id":boot_id()}
            release.atomic(ticket,json.dumps(record).encode())
            return {**record,"requires_explicit_owner_approval":True}
        t=json.loads(release.secure_read(ticket,8192))
        if t.get("boot_id")!=boot_id() or t["plan"]!=p or t["expires"]<=time.time() or not secrets.compare_digest(t["confirmation"],req["confirmation"]):raise ValueError("approval")
        from operations import UNITS
        others=list(UNITS.values())+["avc-mcp-adapter-update.service"]
        others.extend("avc-reviewed-"+r.replace("_","-")+".service" for r in ROLES if (TRUST/(r+".json")).is_file())
        for service in others:
            if run("/usr/bin/systemctl","show",service,"-p","ActiveState","--value") not in ("inactive","failed"):
                raise ValueError("maintenance active")
        parameters=validate_parameters(role,t.get("parameters",{}))
        durable_unlink(ticket)
        if role in PARAMETER_ROLES:
            stage_parameters(role,{"plan":p,"parameters":parameters,"expires":t["expires"]})
        try:
            run("/usr/bin/systemctl","start","--no-block",p["unit"])
        except BaseException:
            if role in PARAMETER_ROLES:durable_unlink(approved_path(role),missing_ok=True)
            raise
        return {"accepted":True,"completed":False,"plan":p,"parameters":parameters}

def reviewed_results(unit):
    results={}
    for role in ROLES:
        if (TRUST/(role+".json")).is_file():
            state=unit("avc-reviewed-"+role.replace("_","-")+".service")
            results[role]={k:state.get(k) for k in ("ActiveState","Result","ExecMainStatus","InvocationID")}
    # Only the current systemd invocation can claim a rehearsal result.
    if "restore_rehearsal" in results:
        path=CONTROL/"restore-rehearsal.json"
        try:
            record=json.loads(release.secure_read(path,4096))
            valid=(set(record)=={"status","phase","archive_sha256","invocation_id","utc"}
                and record["status"] in ("passed","failed")
                and record["phase"] in ("preflight","decrypt","catalog","agent_cleanup","initdb","start","restore","verify","complete")
                and type(record["utc"]) is int
                and isinstance(record["archive_sha256"],str)
                and re.fullmatch("[a-f0-9]{64}|",record["archive_sha256"])
                and isinstance(record["invocation_id"],str)
                and re.fullmatch("[a-f0-9]{32}",record["invocation_id"])
                and record["invocation_id"]==results["restore_rehearsal"]["InvocationID"]
                and (record["status"]!="passed" or record["phase"]=="complete"))
            if valid:results["restore_rehearsal"]["rehearsal"]=record
        except (OSError,ValueError,RuntimeError,TypeError):pass
    return {"reviewed":results}

