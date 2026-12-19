"""Immutable authenticated MCP entry points for updating only the unprivileged adapter."""
import asyncio,json,socket
from typing import Literal
from mcp.types import ToolAnnotations
TOOL_NAMES=("prepare_reviewed_action","execute_reviewed_action","prepare_adapter_update","prepare_adapter_rollback","execute_adapter_update")

def broker(request,token):
    data=json.dumps({"token":token,**request},separators=(",",":")).encode()+b"\n"
    if len(data)>24576:raise ValueError("request too large")
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
        s.settimeout(14);s.connect("/run/avc-admin-broker.sock")
        s.sendall(data);s.shutdown(socket.SHUT_WR)
        response=bytearray()
        while True:
            block=s.recv(4096)
            if not block:break
            response.extend(block)
            if len(response)>65536:raise RuntimeError("response too large")
    result=json.loads(response)
    if not isinstance(result,dict) or not result.get("ok"):raise RuntimeError("Adapter update refused; inspect audit status.")
    return result["result"]

def register(mcp,SCOPE,TOKEN,slots):
    from maintenance_v2 import ROLES
    async def reviewed(role,confirmation=None,parameters=None):
        if role not in ROLES or not {"infra:read","infra:"+ROLES[role]}<=SCOPE.get():raise RuntimeError("Insufficient OAuth scope")
        req={"operation":role,"kind":"review_prepare" if confirmation is None else "review_execute"}
        if confirmation is not None:req["confirmation"]=confirmation
        elif parameters is not None:req["parameters"]=parameters
        async with slots:return await asyncio.to_thread(broker,req,TOKEN.get())
    async def prepare_reviewed_action(role:str,parameters:dict|None=None)->dict:return await reviewed(role,parameters=parameters)
    async def execute_reviewed_action(role:str,confirmation:str)->dict:return await reviewed(role,confirmation)
    for fn in (prepare_reviewed_action,execute_reviewed_action):
        mcp.tool(name=fn.__name__,description="Only locally provisioned, independently reviewed operations. Show exact plan and parameters. Execute only on explicit one-use owner approval. See reviewed_inventory.",
            annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=True,idempotentHint=False,openWorldHint=False),
            meta={"securitySchemes":[{"type":"oauth2","scopes":["infra:read"]}]})(fn)
    async def remote(req):
        if not {"infra:read","infra:system"}<=SCOPE.get():raise RuntimeError("Insufficient OAuth scope")
        async with slots:return await asyncio.to_thread(broker,req,TOKEN.get())
    async def prepare_adapter_update(manifest:str)->dict:
        return await remote({"kind":"prepare_adapter","operation":"update_adapter","manifest":manifest})
    async def prepare_adapter_rollback()->dict:
        return await remote({"kind":"prepare_adapter","operation":"rollback_adapter"})
    async def execute_adapter_update(operation:Literal["update_adapter","rollback_adapter"],confirmation:str)->dict:
        return await remote({"kind":"execute_adapter","operation":operation,"confirmation":confirmation})
    for name,fn,descr,critical in (
        ("prepare_adapter_update",prepare_adapter_update,"Prepare exact revision and SHA256 manifest for admin_tools.py only. Show all details and obtain explicit owner approval.",False),
        ("prepare_adapter_rollback",prepare_adapter_rollback,"Prepare rollback of the unprivileged MCP adapter to its previous verified bytes. Obtain explicit owner approval.",False),
        ("execute_adapter_update",execute_adapter_update,"CRITICAL: exact one-use owner approval required. Updates only the unprivileged MCP adapter. Never synthesize approval.",True)):
        mcp.tool(name=name,description=descr,annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=critical,idempotentHint=False,openWorldHint=False),meta={"securitySchemes":[{"type":"oauth2","scopes":["infra:read","infra:system"]}]})(fn)
