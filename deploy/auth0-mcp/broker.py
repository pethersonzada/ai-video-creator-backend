"""Root socket worker. Exact operations only; verifies the same signed bearer independently."""
import fcntl, hashlib, json, os, pathlib, re, secrets, shutil, socket, sqlite3, subprocess, sys, time
from urllib.parse import quote
from policy import authenticate, READ, OWNER
from operations import READ_OPS,MUTATIONS,UNITS
import release_selection as selection
import release_control as release
import adapter_update as updater
import maintenance_v2

STATE=pathlib.Path("/var/lib/avc-admin-control")
BACKUPS=pathlib.Path("/var/backups/ai-video-creator")
ENV={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C","HOME":"/root"}
STATUS={"queued","running","cancel_requested","cancelled","interrupted","failed","succeeded","completed","started","ok"}
CODES=set("invalid_storyboard production_contract_invalid incomplete_output rate_limit circuit_open model_unavailable structured_output_unavailable provider_timeout network upstream upstream_deadline local_quota provider_disabled auth_failed billing_blocked price_not_zero trial_expired job_deadline queue_deadline restart invalid_provider_response invalid_json request_rejected credential_unreadable credential_echo_blocked".split())

def run(*args,timeout=7):
    p=subprocess.run(args,stdin=subprocess.DEVNULL,capture_output=True,timeout=timeout,cwd="/",env=ENV)
    if p.returncode or len(p.stdout)>524288:raise RuntimeError("fixed command failed")
    return p.stdout.decode("utf-8","replace").strip()

def db(sql):
    out=run("/usr/sbin/runuser","-u","postgres","--","/usr/bin/psql","-XAtq","-v","ON_ERROR_STOP=1","-d","ai_video","-c","SET statement_timeout='3000ms'; "+sql)
    return json.loads(out)

def unit(name):
    out=run("/usr/bin/systemctl","show",name,"--property=Id,LoadState,ActiveState,SubState,Result,ExecMainStatus,MainPID,MemoryMax,NoNewPrivileges,User,InvocationID,ExecMainStartTimestamp,ExecMainExitTimestamp","--no-pager")
    return dict(x.split("=",1) for x in out.splitlines() if "=" in x)

def counts():
    return db("SELECT coalesce(json_agg(t),'[]'::json) FROM (SELECT CASE WHEN status IN ('queued','running','cancel_requested','cancelled','interrupted','failed','succeeded') THEN status ELSE 'other' END AS state,count(*) AS count FROM video_jobs GROUP BY 1) t;")

def render_status():
    # Only known, locally configured AVC render storage. Never return env contents.
    root=None
    for line in pathlib.Path("/etc/ai-video-creator.env").read_text().splitlines():
        if line.startswith("AVC_RENDER_ROOT="):
            root=line.split("=",1)[1].strip().strip("'\"")
    if not root:return {"available":False,"reason":"render_root_not_configured"}
    if not re.fullmatch(r"/var/lib/[A-Za-z0-9_./-]{1,180}",root) or ".." in root.split("/"):
        return {"available":False,"reason":"render_path_not_allowlisted"}
    if not (root.startswith("/var/lib/ai-video-creator/") or root in ("/var/lib/ai-video-creator","/var/lib/avc-render","/var/lib/ai-video-render")):
        return {"available":False,"reason":"render_path_not_allowlisted"}
    p=pathlib.Path(root)/"tasks.sqlite3"
    if not p.is_file() or p.resolve()!=p:return {"available":False,"reason":"render_ledger_unavailable"}
    try:
        query = """import json,sqlite3,sys
from urllib.parse import quote
with sqlite3.connect("file:"+quote(sys.argv[1])+"?mode=ro",uri=True,timeout=1) as con:
    rows=con.execute("SELECT state,count(*),sum(frames),sum(total) FROM tasks GROUP BY state LIMIT 16").fetchall()
    print(json.dumps(rows))
"""
        raw=run("/usr/sbin/runuser","-u","ai-video","--","/usr/bin/python3","-I","-c",query,str(p))
        rows=json.loads(raw)
        if not isinstance(rows,list) or len(rows)>16:raise ValueError("rows")
        if any(not isinstance(r,list) or len(r)!=4 or type(r[0]) is not str or
               any(x is not None and (type(x) is not int or x<0) for x in r[1:]) for r in rows):
            raise ValueError("row")
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
        return {"available":False,"reason":"render_ledger_unreadable"}
    return {"available":True,"states":[{"state":s if s in STATUS else "other","count":n,"frames":f,"total":t} for s,n,f,t in rows]}

def logs(audit=False):
    args=["/usr/bin/journalctl","--no-pager","-n","100","-o","json","--output-fields=MESSAGE"]
    if audit:
        raw=run(*args,"-t","avc-admin-broker")+"\n"+run(*args,"-u","avc-auth0-mcp.service")
    else:raw=run(*args,"-u","ai-video-creator.service")
    result=[]
    for line in raw.splitlines():
        try:
            x=json.loads(line);msg=x.get("MESSAGE","")
            if not isinstance(msg,str):continue
            item={"utc_epoch":int(x.get("__REALTIME_TIMESTAMP","0"))//1000000}
            if audit:
                m=re.search(r"\b(?:admin_operation|operation)=([a-z_]{1,48}) result=(ok|failed|denied|prepared|accepted)\b",msg)
                if not m:continue
                if m[1] not in set(maintenance_v2.ROLES)|set(READ_OPS)|set(MUTATIONS)|{"select_release","ping","server_status","service_status","port_status","worker_status","health_check","write_probe","file_write","read","prepare","execute","update_adapter","rollback_adapter"}:continue
                item.update(operation=m[1],result=m[2])
            else:
                m=re.search(r"\b(job_failed|job_completed|job_started|job_interrupted|production_attempt_failed|queue_database_unavailable)\b",msg)
                if not m:continue
                item["event"]=m[1]
                c=re.search(r"\bcode=([a-z_]{1,48})\b",msg)
                if c:item["code"]=c[1] if c[1] in CODES else "other_redacted"
                # Expose only a known schema path and Pydantic error type, never arbitrary text.
                issues=re.search(r"\bissues=([^\r\n]{0,1000})",msg)
                if issues:
                    safe=[]
                    for issue in issues[1].split(","):
                        if re.fullmatch(r"(?:scenes|board|cast)(?:\.[a-zA-Z_][a-zA-Z_0-9]{0,30}|\.[0-9]{1,2}){0,12}:(?:literal_error|missing|extra_forbidden|int_type|float_type|string_type|list_type|too_long|too_short|value_error|string_pattern_mismatch|greater_than_equal|less_than_equal)",issue):safe.append(issue)
                    if safe:item["schema_issues"]=safe[:8]
            result.append(item)
        except (TypeError,ValueError):continue
    return {"events":sorted(result,key=lambda x:x["utc_epoch"])[-40:],"policy":"Allowlisted events only, no raw logs or credentials"}

def backup_status():
    results=[]
    for root,dirs,files in os.walk(BACKUPS,followlinks=False):
        rel=pathlib.Path(root).relative_to(BACKUPS)
        if len(rel.parts)>=3:dirs[:]=[]
        for name in files:
            p=pathlib.Path(root)/name
            if p.is_symlink() or not p.is_file() or not name.endswith((".gpg",".dump",".enc")):continue
            st=p.stat()
            results.append({"encrypted":name.endswith((".gpg",".enc")),"bytes":st.st_size,"mtime":int(st.st_mtime)})
            if len(results)>1000:raise RuntimeError("too many backups")
    return {"count":len(results),"latest":sorted(results,key=lambda x:x["mtime"],reverse=True)[:10],"restore_tested":False,"task":unit(UNITS["create_backup"])}

def git_status():
    p=pathlib.Path("/opt/ai-video-creator/current").resolve(strict=True)
    if not p.is_relative_to("/opt/ai-video-creator"):raise ValueError("deployment path")
    hashes={}
    for n in ("ai_multi.py","production.py","jobs.py","app.py"):
        f=p/n
        if f.is_file() and not f.is_symlink() and f.stat().st_size<2000000:
            data=f.read_bytes()
            hashes[n]=hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()
    rev=None;dirty=None
    # Git status only as the unprivileged application identity; no diffs or remotes.
    if (p/".git").exists():
        try:
            rev=run("/usr/sbin/runuser","-u","ai-video","--","/usr/bin/git","-C",str(p),"rev-parse","HEAD")
            if not re.fullmatch(r"[0-9a-f]{40}",rev):rev=None
            out=run("/usr/sbin/runuser","-u","ai-video","--","/usr/bin/git","--no-optional-locks","-C",str(p),"-c","core.fsmonitor=false","status","--porcelain","--untracked-files=no")
            dirty=bool(out)
        except Exception:pass
    return {"deployment":p.name,"git_revision":rev,"tracked_changes":dirty,"source_blob_hashes":hashes}

def read(op):
    import maintenance_v2 as v2
    if op in v2.SCOPES:return v2.read(op,run,db,unit)
    if op=="release_status":return release.summary()
    if op=="queue_status":return {"storyboard":counts()}
    if op=="generation_status":
        recent=db("SELECT coalesce(json_agg(t),'[]'::json) FROM (SELECT CASE WHEN request->'production'->>'operation' IN ('idea','outline','episode','scene') THEN request->'production'->>'operation' ELSE 'other' END AS stage,status,attempt,CASE WHEN error_code ~ '^[a-z_]{1,48}$' THEN error_code ELSE NULL END AS code,extract(epoch from updated_at)::bigint AS updated FROM video_jobs ORDER BY updated_at DESC LIMIT 8) t;")
        for item in recent:
            if item["status"] not in STATUS:item["status"]="other"
            if item["code"] and item["code"] not in CODES:item["code"]="other_redacted"
        return {"recent_storyboard_jobs":recent,"render":render_status()}
    if op=="database_status":
        return db("SELECT json_build_object('database',current_database(),'server_version',current_setting('server_version'),'size_bytes',pg_database_size(current_database()),'connections',(SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()));")
    if op=="migration_status":
        return db("SELECT json_build_object('video_jobs',to_regclass('video_jobs') IS NOT NULL,'byok_calls',to_regclass('byok_calls') IS NOT NULL,'production_series',to_regclass('production_series') IS NOT NULL,'job_events',to_regclass('job_events') IS NOT NULL,'attempt_column',EXISTS(SELECT 1 FROM information_schema.columns WHERE table_name='video_jobs' AND column_name='attempt'),'migration_ledger',to_regclass('schema_migrations') IS NOT NULL);")
    if op=="backup_status":return backup_status()
    if op=="git_status":return git_status()
    if op=="read_logs":return logs()
    if op=="audit_status":return logs(True)
    if op=="package_status":
        result={}
        for n in ("python3","postgresql","nginx","caddy","ffmpeg","git","docker.io","openssl","gnupg"):
            try:result[n]=run("/usr/bin/dpkg-query","-W","-f=${Version}",n)
            except Exception:result[n]="not confirmed"
        return {"packages":result}
    if op=="security_status":return {"mcp":unit("avc-auth0-mcp.service"),"broker_socket":unit("avc-admin-broker.socket"),"no_arbitrary_shell":True}
    if op=="mcp_update_status":
        root=pathlib.Path("/opt/avc-auth0-mcp")
        result={}
        for name in ("server.py","policy.py","admin_tools.py","operations.py","broker.py","maintenance.sh","adapter_update.py","update_tools.py","maintenance_v2.py","release_control.py","release_selection.py"):
            p=root/name
            if p.is_file() and not p.is_symlink() and p.stat().st_size<2000000:result[name]=hashlib.sha256(p.read_bytes()).hexdigest()
        return {"source_sha256":result,"service":unit("avc-auth0-mcp.service"),"self_update_enabled":True,"self_update_scope":"unprivileged_adapter_only","adapter_update":updater.status(),"update_service":unit(updater.UNIT)}
    if op=="docker_status":
        if not pathlib.Path("/var/run/docker.sock").exists() or not shutil.which("docker",path=ENV["PATH"]):return {"available":False}
        raw=run("/usr/bin/docker","ps","-a","--format","{{.State}}")
        states={}
        for x in raw.splitlines():
            x=x if x in ("running","exited","created","restarting","paused","dead","removing") else "other"
            states[x]=states.get(x,0)+1
        return {"available":True,"states":states}
    if op=="operation_status":
        result={"operations":{k:unit(v) for k,v in UNITS.items()}}
        try:
            raw=run("/usr/bin/journalctl","--no-pager","-n","50","-o","json","--output-fields=MESSAGE","-u",UNITS["deploy_backend"])
            items=[]
            for line in raw.splitlines():
                try:
                    entry=json.loads(line);msg=entry.get("MESSAGE","")
                    match=re.fullmatch(r"Reviewed maintenance failed: (RuntimeError|CalledProcessError|TimeoutExpired|FileExistsError|PermissionError|FileNotFoundError|InterruptedError|ValueError|OSError)",msg)
                    if match:items.append({"utc_epoch":int(entry.get("__REALTIME_TIMESTAMP","0"))//1000000,"failure_category":match[1]})
                    # Keep the separate fixed phase event; never include raw journal data.
                    phase=re.fullmatch(r"Reviewed maintenance phase: (authorize|preflight|ci_verify|source_download|backup_prepare|backup_database|backup_encrypt|backup_decrypt|backup_catalog|backup_agent_cleanup|switch|rollback_switch|journal_complete)",msg)
                    if phase:items.append({"utc_epoch":int(entry.get("__REALTIME_TIMESTAMP","0"))//1000000,"failure_phase":phase[1]})
                except (ValueError,TypeError):continue
            result["deployment_diagnostics"]=items[-10:]
        except Exception:result["deployment_diagnostics_unavailable"]=True
        return result
    raise ValueError("unknown operation")

def ticket(kind,op,confirmation=None):
    if op not in MUTATIONS:raise ValueError("unknown operation")
    f=STATE/"pending.json"
    with (STATE/"ticket.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if kind=="prepare":
            phrase="CONFIRM "+op+" "+secrets.token_hex(8)
            info=release.summary() if op in release.OPS else None
            record={"operation":op,"confirmation":phrase,"expires":int(time.time())+300}
            if info:record["release_digest"]=info["plan_sha256"]
            tmp=STATE/"pending.new"
            tmp.write_text(json.dumps(record));os.replace(tmp,f)
            return {"operation":op,"effect":MUTATIONS[op][1],"confirmation":phrase,"expires_in_seconds":300,
                    "requires_explicit_owner_approval":True,**({"reviewed_release":info} if info else {})}
        if not f.is_file():raise ValueError("no pending approval")
        record=json.loads(f.read_text())
        if record["operation"]!=op or record["expires"]<time.time() or not isinstance(confirmation,str) or not secrets.compare_digest(confirmation,record["confirmation"]):
            raise ValueError("invalid or expired approval")
        if op in release.OPS:
            if unit(UNITS[op]).get("ActiveState") not in ("inactive","failed"):raise ValueError("maintenance active")
            release.stage_approval(STATE,op,record.get("release_digest"))
        f.unlink()
        # One-use approval is bound to the root-owned plan and checked again by the fixed unit.
        try:run("/usr/bin/systemctl","start","--no-block",UNITS[op])
        except Exception:
            if op in release.OPS:release.approval_path(STATE,op).unlink(missing_ok=True)
            raise
        return {"operation":op,"accepted":True,"completed":False,"unit":UNITS[op],"check":"operation_status"}

def handle(req):
    if not isinstance(req,dict) or set(req)-{"token","kind","operation","confirmation","manifest","parameters"}:raise ValueError("invalid request")
    scopes=authenticate(req["token"])
    op=req["operation"];kind=req["kind"]
    if kind in ("review_prepare","review_execute"):
        import maintenance_v2
        return maintenance_v2.reviewed(req,scopes,run)
    if "parameters" in req:raise ValueError("unexpected parameters")
    if kind in ("prepare_adapter","execute_adapter"):
        if not {READ,"infra:system"}<=scopes:raise ValueError("scope")
        if kind=="prepare_adapter":
            if op=="update_adapter" and set(req)=={"token","kind","operation","manifest"}:return updater.prepare(req["manifest"])
            if op=="rollback_adapter" and set(req)=={"token","kind","operation"}:return updater.prepare(rollback=True)
            raise ValueError("request")
        if set(req)!={"token","kind","operation","confirmation"} or op not in ("update_adapter","rollback_adapter"):raise ValueError("request")
        return updater.execute(op,req["confirmation"])
    if op=="select_release" and kind in ("prepare_selection","confirm_selection"):
        if not {READ,"infra:deploy"}<=scopes:raise ValueError("scope")
        if kind=="prepare_selection":
            if set(req)!={"token","kind","operation","manifest"}:raise ValueError("request")
            with (STATE/"ticket.lock").open("a") as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                return selection.prepare(STATE,req["manifest"])
        if set(req)!={"token","kind","operation","confirmation"}:raise ValueError("request")
        return selection.confirm(STATE,req["confirmation"],unit)
    if "manifest" in req:raise ValueError("request")
    required=READ_OPS.get(op) if kind=="read" else MUTATIONS.get(op,(None,None))[0] if kind in ("prepare","execute") else None
    if not required or READ not in scopes or required not in scopes:raise ValueError("scope")
    if kind=="read":return read(op)
    return ticket(kind,op,req.get("confirmation"))

def main():
    if os.geteuid()!=0 or socket.gethostname()!="instance-hunter-amd-84a37a26":return
    op="unknown"
    try:
        raw=sys.stdin.buffer.readline(24577)
        if len(raw)>24576 or not raw.endswith(b"\n"):raise ValueError("request size")
        req=json.loads(raw)
        candidate=req.get("operation") if isinstance(req,dict) else None
        if isinstance(candidate,str) and candidate in set(maintenance_v2.ROLES)|set(READ_OPS)|set(MUTATIONS)|{"select_release","update_adapter","rollback_adapter"}:op=candidate
        data=handle(req)
        result={"ok":True,"result":data}
        outcome="ok"
    except Exception as exc:
        result={"ok":False,"error":"refused or unavailable"}
        outcome="denied"
        # Fixed exception categories only: never include database output, tokens or exception strings.
        category=type(exc).__name__
        if category not in {"JSONDecodeError","RuntimeError","TimeoutExpired","ValueError","PermissionError","FileNotFoundError","OperationalError","InvalidTokenError","ExpiredSignatureError"}:category="other"
        print("broker_failure operation="+op+" category="+category,file=sys.stderr)
    # No tokens, paths from caller or exception details in the journal.
    print("operation="+op+" result="+outcome,file=sys.stderr)
    print(json.dumps(result,ensure_ascii=True,separators=(",",":")))

if __name__=="__main__":main()

