"""AVC-only MCP, no SSH, root, user shell, or access to application secrets."""
import asyncio
import contextvars
import datetime
import json
import logging
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import time
import urllib.request
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse

from policy import (HOST,RESOURCE,META,ISSUER,READ,PROBE,CLIENT,OWNER,JWKS,
                    verify_claims,authenticate,write_probe_at,SCOPES)
import admin_tools
import update_tools

LOG=logging.getLogger("avc-mcp")
LOG.setLevel(logging.INFO)
if not LOG.handlers:
    handler=logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    LOG.addHandler(handler)
LOG.propagate=False
SCOPE=contextvars.ContextVar("avc_scope",default=frozenset())
TOKEN=contextvars.ContextVar("avc_access_token",default="")
AUTH_SLOTS=asyncio.Semaphore(2)
OP_SLOTS=asyncio.Semaphore(2)
STATE=Path("/var/lib/avc-auth0-mcp")
CHALLENGE='Bearer resource_metadata="https://'+HOST+META+'", scope="'+" ".join(sorted(SCOPES))+'"'

def cmd(*args,timeout=4):
    r=subprocess.run(args,stdin=subprocess.DEVNULL,capture_output=True,timeout=timeout,
                     cwd="/",env={"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":"/nonexistent"})
    if r.returncode or len(r.stdout)>32768:
        raise RuntimeError("Command failed")
    return r.stdout.decode("utf-8","replace").strip()

def ping():
    return {"hostname":socket.gethostname(),"utc":datetime.datetime.now(datetime.timezone.utc).isoformat()}

def resources():
    mem={}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k,v=line.split(":",1)
        if k in ("MemTotal","MemAvailable","SwapTotal","SwapFree"):mem[k+"_KiB"]=int(v.split()[0])
    disk=shutil.disk_usage("/")
    def cpu():
        values=list(map(int,Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
        return sum(values),values[3]+values[4]
    t1,i1=cpu();time.sleep(.25);t2,i2=cpu()
    result={"hostname":socket.gethostname(),"uptime_seconds":float(Path("/proc/uptime").read_text().split()[0]),
            "cpu_count":os.cpu_count(),"cpu_percent":round(100*(1-(i2-i1)/(t2-t1)),1) if t2>t1 else None,
            "load_average":os.getloadavg(),"memory":mem,"disk_bytes":{"total":disk.total,"used":disk.used,"free":disk.free}}
    gpu=shutil.which("nvidia-smi",path="/usr/bin:/bin")
    if gpu:
        try:result["nvidia_gpu"]=cmd(gpu,"--query-gpu=name,memory.total,memory.used,utilization.gpu","--format=csv,noheader,nounits")
        except Exception:result["nvidia_gpu"]="query unavailable"
    else:result["nvidia_gpu"]="not detected; other GPU types not probed"
    return result

SERVICES=("ai-video-creator.service","postgresql.service","nginx.service","caddy.service","avc-auth0-mcp.service")
def unit(name):
    try:
        out=cmd("/usr/bin/systemctl","show",name,"--property=Id,LoadState,ActiveState,SubState,MainPID","--no-pager")
        return dict(x.split("=",1) for x in out.splitlines() if "=" in x)
    except Exception:return {"Id":name,"status":"unavailable"}

def service_status():
    return {"services":[unit(n) for n in SERVICES]}

def worker_status():
    raw=cmd("/usr/bin/systemctl","list-unit-files","ai-video-*.service","--no-pager","--no-legend")
    names=[l.split()[0] for l in raw.splitlines() if l.split() and re.fullmatch(r"ai-video-[a-z0-9-]{1,60}\.service",l.split()[0])]
    return {"workers":[unit(n) for n in sorted(set(names))[:8] if n not in SERVICES],
            "api":unit("ai-video-creator.service"),"note":"Worker service state does not establish render capability."}

def port_status():
    result={}
    for port in (80,443,5432,8091,8093):
        with socket.socket() as s:
            s.settimeout(.5)
            result[str(port)]=s.connect_ex(("127.0.0.1",port))==0
    return {"localhost_tcp":result}

def health_check():
    result={}
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for route in ("health","ready"):
        try:
            with opener.open("http://127.0.0.1:8091/"+route,timeout=3) as r:
                raw=json.loads(r.read(8193))
                status=raw.get("status")
                result[route]={"http":r.status,"status":status if status in ("ok","ready","unhealthy") else "other"}
        except Exception:result[route]={"reachable":False}
    return result

def write_probe():
    return write_probe_at(STATE)

TOOLS={
    "ping":(ping,"Confirm the actual AVC Oracle host and UTC time.",READ),
    "server_status":(resources,"Read actual CPU, RAM, disk, uptime and NVIDIA GPU if present.",READ),
    "service_status":(service_status,"Read states of the fixed AVC infrastructure services.","infra:services"),
    "port_status":(port_status,"Test fixed local service ports; no caller-selected target.","infra:network"),
    "worker_status":(worker_status,"Read installed AVC worker service states.","infra:services"),
    "health_check":(health_check,"Query AVC health and readiness on localhost.",READ),
    "write_probe":(write_probe,"Create and read a fixed isolated diagnostic file; never modifies the AVC application.",PROBE)
}
mcp=FastMCP("AI Video Creator Prompter Infrastructure",stateless_http=True,json_response=True,
            streamable_http_path="/infra/mcp",
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
              allowed_hosts=[HOST,HOST+":443","127.0.0.1:8093"],
              allowed_origins=["https://"+HOST,"https://chatgpt.com"]))
def register(name,fn,description,scope):
    async def tool()->dict:
        if scope not in SCOPE.get():
            LOG.warning("operation=%s result=denied",name)
            raise RuntimeError("Insufficient OAuth scope")
        start=time.monotonic()
        try:
            # Serialize writes and avoid probe readback races. Each subprocess is bounded.
            async with OP_SLOTS:
                if name=="write_probe":
                    async with PROBE_LOCK:result=await asyncio.to_thread(fn)
                else:result=await asyncio.to_thread(fn)
            LOG.info("operation=%s result=ok elapsed_ms=%d",name,int((time.monotonic()-start)*1000))
            return result
        except Exception:
            LOG.warning("operation=%s result=failed",name)
            raise RuntimeError("AVC operation failed") from None
    mcp.tool(name=name,description=description,annotations=ToolAnnotations(
        readOnlyHint=name!="write_probe",destructiveHint=False,idempotentHint=name!="write_probe",openWorldHint=False),
        meta={"securitySchemes":[{"type":"oauth2","scopes":[READ] if scope==READ else [READ,scope]}]})(tool)
PROBE_LOCK=asyncio.Lock()
for n,(fn,desc,scope) in TOOLS.items():register(n,fn,desc,scope)
admin_tools.register(mcp,SCOPE,TOKEN,STATE,OP_SLOTS)
update_tools.register(mcp,SCOPE,TOKEN,OP_SLOTS)
downstream=mcp.streamable_http_app()

async def answer(scope,receive,send,status,data,headers=None):
    await JSONResponse(data,status_code=status,headers={"Cache-Control":"no-store",**(headers or {})})(scope,receive,send)

async def app(scope,receive,send):
    if scope["type"]=="lifespan":return await downstream(scope,receive,send)
    if scope["type"]!="http":return
    rpc="none"
    headers={}
    for k,v in scope["headers"]:
        k=k.decode("latin1").lower()
        if k in headers and k in ("host","origin","authorization","content-length"):
            return await answer(scope,receive,send,400,{"error":"duplicate header"})
        headers[k]=v.decode("latin1")
    if headers.get("host") not in (HOST,HOST+":443","127.0.0.1:8093"):
        return await answer(scope,receive,send,421,{"error":"invalid host"})
    if headers.get("origin") not in (None,"https://"+HOST,"https://chatgpt.com"):
        return await answer(scope,receive,send,403,{"error":"invalid origin"})
    if scope["path"] in (META,"/.well-known/oauth-protected-resource") and scope["method"]=="GET":
        return await answer(scope,receive,send,200,{"resource":RESOURCE,"authorization_servers":[ISSUER],
               "scopes_supported":sorted(SCOPES)+["offline_access"],"bearer_methods_supported":["header"]})
    if scope["path"]!="/infra/mcp":
        return await answer(scope,receive,send,404,{"error":"not found"})
    auth=headers.get("authorization","")
    if not auth.startswith("Bearer ") or len(auth)>16391:
        return await answer(scope,receive,send,401,{"error":"authentication required"},{"WWW-Authenticate":CHALLENGE})
    try:
        async with AUTH_SLOTS:scopes=await asyncio.to_thread(authenticate,auth[7:])
    except Exception:
        LOG.warning("oauth_denied")
        return await answer(scope,receive,send,401,{"error":"invalid access token"},{"WWW-Authenticate":CHALLENGE+', error="invalid_token"'})
    if scope["method"]=="POST":
        body=bytearray()
        deadline=time.monotonic()+8
        while True:
            try:msg=await asyncio.wait_for(receive(),timeout=max(.01,deadline-time.monotonic()))
            except asyncio.TimeoutError:return await answer(scope,receive,send,408,{"error":"request timeout"})
            if msg["type"]=="http.disconnect":return
            body.extend(msg.get("body",b""))
            if len(body)>65536:return await answer(scope,receive,send,413,{"error":"body too large"})
            if not msg.get("more_body",False):break
        # Enforce write scope at the authenticated HTTP boundary as well as inside tool.
        try:request=json.loads(body)
        except (ValueError,TypeError):request=None
        if isinstance(request,dict) and request.get("method") in ("initialize","notifications/initialized","tools/list","tools/call","ping","resources/list","resources/templates/list","prompts/list"):
            rpc=request["method"]
        if isinstance(request,list):return await answer(scope,receive,send,400,{"error":"batch requests unsupported"})
        if isinstance(request,dict) and request.get("method")=="tools/call" and isinstance(request.get("params"),dict) and request["params"].get("name")=="write_probe" and PROBE not in scopes:
            return await answer(scope,receive,send,403,{"error":"insufficient scope"},{"WWW-Authenticate":CHALLENGE+', error="insufficient_scope"'})
        original=receive;delivered=False
        async def replay():
            nonlocal delivered
            if delivered:return await original()
            delivered=True
            return {"type":"http.request","body":bytes(body),"more_body":False}
        receive=replay
    token=SCOPE.set(scopes);bearer=TOKEN.set(auth[7:])
    async def observed_send(message):
        if message["type"]=="http.response.start":
            LOG.info("mcp_http method=%s rpc=%s status=%d",scope["method"],rpc,message["status"])
        await send(message)
    try:return await downstream(scope,receive,observed_send)
    finally:
        TOKEN.reset(bearer);SCOPE.reset(token)
