"""Authenticated MCP admin adapters. No arbitrary paths, commands or privileged subprocess."""
import asyncio,hashlib,json,logging,os,re,socket,tempfile
from pathlib import Path
from typing import Literal
from mcp.types import ToolAnnotations
from operations import READ_OPS,MUTATIONS
LOG=logging.getLogger("avc-mcp")
TOOL_NAMES=tuple(READ_OPS)+("auth_scopes","workspace_list","file_read","file_write","prepare_operation","execute_operation","prepare_release","confirm_release")
Action=Literal["restart_service","create_backup","deploy_backend","rollback_backend"]
NAME=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\.(txt|md|json|py|sh|sql)")
LIMIT=16000

def broker(request,token):
    data=json.dumps({"token":token,**request},separators=(",",":")).encode()+b"\n"
    if len(data)>24576:raise ValueError("request too large")
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
        s.settimeout(14)
        s.connect("/run/avc-admin-broker.sock")
        s.sendall(data);s.shutdown(socket.SHUT_WR)
        response=bytearray()
        while True:
            block=s.recv(4096)
            if not block:break
            response.extend(block)
            if len(response)>65536:raise RuntimeError("response too large")
    result=json.loads(response)
    if not isinstance(result,dict) or not result.get("ok"):
        raise RuntimeError("Operation refused or unavailable; inspect audit status.")
    return result["result"]

def safe_path(state,name):
    if not NAME.fullmatch(name) or ".." in name:raise ValueError("invalid workspace filename")
    folder=state/"workspace"
    folder.mkdir(mode=0o700,exist_ok=True)
    if folder.is_symlink():raise ValueError("workspace symlink")
    path=folder/name
    if path.is_symlink() or (path.exists() and not path.is_file()):raise ValueError("invalid file")
    return path

def file_read_at(state,name):
    p=safe_path(state,name)
    with p.open("rb") as f:data=f.read(LIMIT+1)
    if len(data)>LIMIT:raise ValueError("file too large")
    return {"name":name,"content":data.decode("utf-8"),"sha256":hashlib.sha256(data).hexdigest()}

def file_write_at(state,name,content,expected_sha256):
    p=safe_path(state,name);data=content.encode("utf-8")
    if len(data)>LIMIT:raise ValueError("file too large")
    current=file_read_at(state,name)["sha256"] if p.exists() else "NEW"
    if expected_sha256!=current:raise ValueError("stale file hash")
    if current=="NEW" and len(list(p.parent.iterdir()))>=64:raise ValueError("workspace full")
    fd,tmp=tempfile.mkstemp(prefix=".stage-",dir=p.parent)
    try:
        with os.fdopen(fd,"wb") as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(tmp,p)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return {"name":name,"sha256":hashlib.sha256(data).hexdigest(),"bytes":len(data),"live_code_modified":False}

def register(mcp,SCOPE,TOKEN,STATE,slots):
    workspace_lock=asyncio.Lock()
    def require(scope):
        if scope not in SCOPE.get():
            LOG.warning("admin_scope_denied scope=%s",scope)
            raise RuntimeError("Insufficient OAuth scope")
    def add(name,fn,desc,scopes,write=False,critical=False):
        mcp.tool(name=name,description=desc,annotations=ToolAnnotations(
            readOnlyHint=not write,destructiveHint=critical,idempotentHint=not write,openWorldHint=False),
            meta={"securitySchemes":[{"type":"oauth2","scopes":list(dict.fromkeys(scopes))}]})(fn)
    async def remote(request,scope):
        require(scope)
        try:
            async with slots:out=await asyncio.to_thread(broker,request,TOKEN.get())
            LOG.info("admin_operation=%s result=ok",request["kind"])
            return out
        except Exception:
            LOG.warning("admin_operation=%s result=failed",request["kind"])
            raise RuntimeError("Operation refused or unavailable; inspect audit status.") from None
    def register_read(name,scope):
        async def tool()->dict:return await remote({"kind":"read","operation":name},scope)
        add(name,tool,"Read fixed AVC diagnostic: "+name+". No arbitrary commands or confidential data.",["infra:read",scope])
    for name,scope in READ_OPS.items():register_read(name,scope)
    async def auth_scopes()->dict:return {"scopes":sorted(SCOPE.get())}
    add("auth_scopes",auth_scopes,"Read validated OAuth scopes only; no token disclosure.",["infra:read"])
    async def workspace_list()->dict:
        require("infra:files")
        async with workspace_lock:
            folder=safe_path(STATE,"placeholder.txt").parent
            return {"files":sorted(p.name for p in folder.iterdir() if p.is_file() and not p.is_symlink() and NAME.fullmatch(p.name))[:64]}
    add("workspace_list",workspace_list,"List isolated staging files, not live project sources.",["infra:read","infra:files"])
    async def file_read(name:str)->dict:
        require("infra:files")
        async with workspace_lock:return file_read_at(STATE,name)
    add("file_read",file_read,"Read UTF-8 staging file; max 16000 bytes. No secrets or production paths.",["infra:read","infra:files"])
    async def file_write(name:str,content:str,expected_sha256:str)->dict:
        require("infra:files")
        async with workspace_lock:out=file_write_at(STATE,name,content,expected_sha256)
        LOG.info("admin_operation=file_write result=ok")
        return out
    add("file_write",file_write,"Create or modify isolated staging file using NEW or current SHA256. Never deploys.",["infra:read","infra:files"],write=True)
    async def prepare_operation(operation:Action)->dict:
        return await remote({"kind":"prepare","operation":operation},MUTATIONS[operation][0])
    add("prepare_operation",prepare_operation,"Prepare a single fixed critical operation; show returned action and confirmation to the owner, obtain explicit approval before execute.",["infra:read"],write=True)
    async def execute_operation(operation:Action,confirmation:str)->dict:
        return await remote({"kind":"execute","operation":operation,"confirmation":confirmation},MUTATIONS[operation][0])
    add("execute_operation",execute_operation,"CRITICAL: execute only after the owner explicitly confirms the exact current prepared operation. One-use expiring confirmation. Never synthesize approval.",["infra:read"],write=True,critical=True)

    async def prepare_release(manifest:str)->dict:
        return await remote({"kind":"prepare_selection","operation":"select_release","manifest":manifest},"infra:deploy")
    add("prepare_release",prepare_release,"Prepare exact backend manifest (revision, branch, run_id, files with before/after blob hashes, guards). Show all details and obtain explicit owner approval. Does not deploy.",["infra:read","infra:deploy"],write=True)
    async def confirm_release(confirmation:str)->dict:
        return await remote({"kind":"confirm_selection","operation":"select_release","confirmation":confirmation},"infra:deploy")
    add("confirm_release",confirm_release,"Select exactly the prepared release only after explicit owner approval. Separate deployment approval required. Never synthesize approval.",["infra:read","infra:deploy"],write=True,critical=True)
# AVC homologation: adapter-only update/rollback marker; no runtime behavior change.
