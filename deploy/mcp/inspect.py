#!/usr/bin/python3 -I
"""Root-owned fixed inspection commands; no user-controlled command or SQL."""
import datetime, json, os, pathlib, re, shutil, socket, subprocess, sys
HOST="instance-hunter-amd-84a37a26"
ENV={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C","HOME":"/root"}
OPS=("ssh_ping","server_status","resource_usage","service_status","read_logs","worker_status","queue_status","backup_status","health_check")
SERVICES=("ai-video-creator.service","postgresql.service","caddy.service")
CODES=set("circuit_open model_unavailable invalid_storyboard production_contract_invalid invalid_provider_response provider_timeout network upstream upstream_deadline incomplete_output rate_limit price_not_zero local_quota auth_failed billing_blocked credential_unreadable provider_disabled trial_expired queue_timeout execution_timeout restart database_unavailable cancelled".split())

def run(*args,timeout=8):
    p=subprocess.run(args,stdin=subprocess.DEVNULL,capture_output=True,timeout=timeout,cwd="/",env=ENV)
    if p.returncode or len(p.stdout)>262144:raise RuntimeError("command failed")
    return p.stdout.decode("utf-8","replace").strip()

def query(sql):
    return json.loads(run("/usr/sbin/runuser","-u","postgres","--","/usr/bin/psql","-XAt","-v","ON_ERROR_STOP=1","-d","ai_video","-c","SET statement_timeout='4000ms'; "+sql).splitlines()[-1])

def service(name):
    s=run("/usr/bin/systemctl","show",name,"--property=Id,LoadState,ActiveState,SubState,MainPID","--no-pager")
    return dict(line.split("=",1) for line in s.splitlines() if "=" in line)

def workers():
    raw=run("/usr/bin/systemctl","list-unit-files","ai-video-*.service","--no-legend","--no-pager")
    names=[line.split()[0] for line in raw.splitlines() if line.split() and re.fullmatch(r"ai-video-[a-z0-9-]{1,60}\.service",line.split()[0])]
    return [service(n) for n in sorted(set(names))[:8] if n not in SERVICES]

def safe_logs():
    raw=run("/usr/bin/journalctl","-u","ai-video-creator.service","-n","100","--output=json","--no-pager")
    results=[]
    for line in raw.splitlines():
        try:
            x=json.loads(line);msg=x.get("MESSAGE","")
            if not isinstance(msg,str):continue
            match=re.search(r"\b(job_failed|job_completed|job_started|job_interrupted|queue_database_unavailable|job_cancelled)\b",msg)
            if not match:continue
            item={"event":match.group(1),"at":int(x.get("__REALTIME_TIMESTAMP","0"))//1000000}
            code=re.search(r"\bcode=([a-z_]{1,48})\b",msg)
            if code:item["code"]=code.group(1) if code.group(1) in CODES else "other_redacted"
            results.append(item)
        except (ValueError,TypeError):continue
    return {"events":results[-40:],"policy":"Known event names and error codes only; arbitrary messages omitted."}

def health():
    result={}
    for route in ("health","ready"):
        try:
            raw=json.loads(run("/usr/bin/curl","--noproxy","*","-fsS","--max-time","3","http://127.0.0.1:8091/"+route))
            result[route]={"reachable":True,"status":raw.get("status") if raw.get("status") in ("ok","ready","healthy","unhealthy") else "other"}
        except Exception:result[route]={"reachable":False}
    return result

def resources():
    info={}
    for line in pathlib.Path("/proc/meminfo").read_text().splitlines():
        k,v=line.split(":",1)
        if k in ("MemTotal","MemAvailable","SwapTotal","SwapFree"):info[k+"_KiB"]=int(v.split()[0])
    disk=shutil.disk_usage("/")
    data={"logical_cpus":os.cpu_count(),"load_average":os.getloadavg(),"memory":info,
          "disk_bytes":{"total":disk.total,"used":disk.used,"free":disk.free}}
    if shutil.which("nvidia-smi",path=ENV["PATH"]):
        try:data["nvidia_gpu"]=run("/usr/bin/nvidia-smi","--query-gpu=name,memory.total,memory.used,utilization.gpu","--format=csv,noheader,nounits",timeout=3)
        except Exception:data["nvidia_gpu"]="unavailable"
    else:data["nvidia_gpu"]="not detected; other GPU types not probed"
    return data

def backups():
    root=pathlib.Path("/var/backups/ai-video-creator")
    found=[]
    if root.is_dir():
        for current,dirs,names in os.walk(root,followlinks=False):
            rel=pathlib.Path(current).relative_to(root)
            if len(rel.parts)>=3:dirs[:]=[]
            for n in names:
                p=pathlib.Path(current)/n
                if p.is_symlink() or not p.is_file():continue
                if n.endswith((".gpg",".dump")):
                    s=p.stat();found.append((n.endswith(".gpg"),s.st_mtime,s.st_size))
                    if len(found)>1000:raise RuntimeError("backup count exceeds limit")
    return {"encrypted_count":sum(x[0] for x in found),"unencrypted_count":sum(not x[0] for x in found),
            "newest_encrypted_at":max((int(x[1]) for x in found if x[0]),default=None),
            "restore_verified":False}

def operation(op):
    if op=="ssh_ping":return {"hostname":socket.gethostname(),"utc":datetime.datetime.now(datetime.timezone.utc).isoformat()}
    if op=="server_status":return {"hostname":socket.gethostname(),"uptime_seconds":float(pathlib.Path("/proc/uptime").read_text().split()[0]),"kernel":os.uname().release}
    if op=="resource_usage":return resources()
    if op=="service_status":return {"services":[service(n) for n in SERVICES]}
    if op=="worker_status":return {"workers":workers(),"api":service("ai-video-creator.service"),"note":"Absence of separate worker unit is not proof of render availability."}
    if op=="read_logs":return safe_logs()
    if op=="health_check":return health()
    if op=="backup_status":return backups()
    if op=="queue_status":
        return {"jobs":query("SELECT coalesce(json_agg(t),'[]'::json) FROM (SELECT status,count(*) AS count FROM video_jobs GROUP BY status) t;"),
                "provider_calls_last_hour":query("SELECT coalesce(json_agg(t),'[]'::json) FROM (SELECT provider,status,count(*) AS count FROM byok_calls WHERE created_at>now()-interval '1 hour' GROUP BY provider,status LIMIT 100) t;")}
    raise ValueError("unknown operation")

if __name__=="__main__":
    if os.geteuid()!=0 or socket.gethostname()!=HOST or len(sys.argv)!=2 or sys.argv[1] not in OPS:sys.exit(2)
    op=sys.argv[1]
    try:
        data=operation(op)
        run("/usr/bin/logger","-t","avc-mcp-ops","operation="+op+" result=ok")
        print(json.dumps({"operation":op,"data":data},ensure_ascii=True))
    except Exception:
        try:run("/usr/bin/logger","-t","avc-mcp-ops","operation="+op+" result=failed")
        except Exception:pass
        sys.exit(1)
