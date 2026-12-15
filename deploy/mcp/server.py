"""AVC administrative MCP, read-only. OAuth authorization applies before dispatch."""
import asyncio, base64, json, logging, os, re, subprocess, tempfile, time
import jwt
from jwt import PyJWKClient
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse

HOST = "137-131-243-114.sslip.io"
RESOURCE = "https://" + HOST + "/mcp"
META_PATH = "/.well-known/oauth-protected-resource/mcp"
ISSUER = os.environ.get("AVC_CLERK_ISSUER", "")
OWNER = os.environ.get("AVC_OWNER_SUB", "")
if not re.fullmatch(r"https://[a-z0-9-]+\.clerk\.accounts\.dev", ISSUER):
    raise RuntimeError("Unconfigured Clerk development issuer")
if not re.fullmatch(r"user_[A-Za-z0-9]{10,80}", OWNER):
    raise RuntimeError("Unconfigured owner")
JWKS = PyJWKClient(ISSUER + "/.well-known/jwks.json", timeout=5, lifespan=300)
CHALLENGE = 'Bearer resource_metadata="' + "https://" + HOST + META_PATH + '", scope="openid"'
LOG = logging.getLogger("avc-mcp")
OPS = {
    "ssh_ping": "Confirm dedicated SSH connection and server identity.",
    "server_status": "Read hostname, uptime and kernel.",
    "resource_usage": "Read CPU, RAM, disk and NVIDIA GPU if available.",
    "service_status": "Read allowlisted AVC, PostgreSQL and Caddy service states.",
    "read_logs": "Read recent AVC events with strict field allowlist; never raw log text.",
    "worker_status": "Read installed AVC worker service states; not a rendering test.",
    "queue_status": "Read aggregate counts and recent provider outcomes from PostgreSQL.",
    "backup_status": "Read aggregate backup file metadata, not contents or restore verification.",
    "health_check": "Read local AVC API readiness and health."
}
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
mcp = FastMCP("AI Video Creator Infrastructure", stateless_http=True, json_response=True,
              streamable_http_path="/mcp",
              transport_security=TransportSecuritySettings(
                  enable_dns_rebinding_protection=True,
                  allowed_hosts=[HOST, HOST+":443", "127.0.0.1:8093"],
                  allowed_origins=["https://"+HOST, "https://chatgpt.com"]))
slots = asyncio.Semaphore(2)
auth_slots = asyncio.Semaphore(4)

def claims(token, key):
    header = jwt.get_unverified_header(token)
    if header.get("alg") != "RS256" or header.get("typ") != "at+jwt":
        raise ValueError("Not OAuth access JWT")
    data = jwt.decode(token, key, algorithms=["RS256"], issuer=ISSUER,
                      audience=RESOURCE,
                      options={"require":["iss","aud","sub","exp","iat"]}, leeway=5)
    if data["sub"] != OWNER or data["aud"] not in (RESOURCE, [RESOURCE]):
        raise ValueError("Wrong owner or resource")
    scope = data.get("scope", "")
    if not isinstance(scope, str) or "openid" not in scope.split():
        raise ValueError("Required scope missing")
    return data

def authenticate(token):
    if len(token)>16384 or token.count(".")!=2:
        raise ValueError("JWT required")
    h=jwt.get_unverified_header(token)
    if h.get("alg")!="RS256" or h.get("typ")!="at+jwt" or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}",h.get("kid","")):
        raise ValueError("Invalid token header")
    # Reject obviously unrelated tokens before contacting the public JWKS; never trust
    # unsigned claims to authorize. The signed claims are verified again below.
    unsigned=jwt.decode(token,options={"verify_signature":False})
    if unsigned.get("sub")!=OWNER or unsigned.get("iss")!=ISSUER or unsigned.get("aud") not in (RESOURCE,[RESOURCE]):
        raise ValueError("Wrong token target")
    return claims(token,JWKS.get_signing_key_from_jwt(token).key)

def _ssh_transport(op, known_hosts="/etc/avc-mcp/known_hosts"):
    # Only ssh_call is exposed to the tool layer; bootstrap uses this for negative tests.
    secret=base64.b64decode(os.environ["AVC_SSH_KEY_B64"],validate=True)
    if len(secret)>8192 or not secret.startswith(b"-----BEGIN OPENSSH PRIVATE KEY-----"):
        raise ValueError("Invalid SSH credential")
    with tempfile.NamedTemporaryFile(dir="/run/avc-mcp",prefix="identity-",mode="wb") as key:
        os.fchmod(key.fileno(),0o600)
        key.write(secret);key.flush()
        args=["/usr/bin/ssh","-F","/dev/null","-T","-i",key.name,
              "-o","IdentitiesOnly=yes","-o","IdentityAgent=none","-o","BatchMode=yes",
              "-o","StrictHostKeyChecking=yes","-o","UserKnownHostsFile="+known_hosts,
              "-o","GlobalKnownHostsFile=/dev/null","-o","HostKeyAlgorithms=ssh-ed25519",
              "-o","ConnectTimeout=4","-o","ServerAliveInterval=3","-o","ServerAliveCountMax=1",
              "-o","LogLevel=ERROR","avc-mcp-ssh@127.0.0.1",op]
        r=subprocess.run(args,stdin=subprocess.DEVNULL,capture_output=True,timeout=18,
                         env={"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":"/nonexistent"})
    return r

def ssh_call(op):
    if op not in OPS:
        raise ValueError("Unknown operation")
    r=_ssh_transport(op)
    if r.returncode or len(r.stdout)>48000:
        raise RuntimeError("Restricted SSH operation failed")
    data=json.loads(r.stdout)
    if not isinstance(data,dict) or data.get("operation")!=op:
        raise RuntimeError("Invalid response")
    return data

def register(op, description):
    async def tool() -> dict:
        started=time.monotonic()
        try:
            async with slots:
                result=await asyncio.to_thread(ssh_call,op)
            LOG.info("operation=%s result=ok ms=%d",op,int((time.monotonic()-started)*1000))
            return result
        except Exception:
            LOG.warning("operation=%s result=failed",op)
            raise RuntimeError("AVC SSH operation failed; check local audit.") from None
    mcp.tool(name=op,description=description,annotations=READ,
             meta={"securitySchemes":[{"type":"oauth2","scopes":["openid"]}]})(tool)

for name, description in OPS.items():
    register(name,description)
downstream=mcp.streamable_http_app()

async def respond(scope,receive,send,status,body,headers=None):
    await JSONResponse(body,status_code=status,headers={"Cache-Control":"no-store",**(headers or {})})(scope,receive,send)

async def app(scope,receive,send):
    if scope["type"]=="lifespan":
        return await downstream(scope,receive,send)
    if scope["type"]!="http":
        return
    headers={}
    for k,v in scope["headers"]:
        name=k.decode("latin1").lower()
        if name in ("authorization","host","origin","content-length") and name in headers:
            return await respond(scope,receive,send,400,{"error":"duplicate header"})
        headers[name]=v.decode("latin1")
    if headers.get("host") not in (HOST,HOST+":443","127.0.0.1:8093"):
        return await respond(scope,receive,send,421,{"error":"invalid host"})
    if headers.get("origin") not in (None,"https://"+HOST,"https://chatgpt.com"):
        return await respond(scope,receive,send,403,{"error":"invalid origin"})
    path=scope["path"]
    if path in (META_PATH,"/.well-known/oauth-protected-resource") and scope["method"]=="GET":
        return await respond(scope,receive,send,200,{"resource":RESOURCE,
            "authorization_servers":[ISSUER],"scopes_supported":["openid"],"bearer_methods_supported":["header"]})
    if path!="/mcp":
        return await respond(scope,receive,send,404,{"error":"not found"})
    auth=headers.get("authorization","")
    if not auth.startswith("Bearer ") or len(auth)>16391:
        return await respond(scope,receive,send,401,{"error":"authentication required"},{"WWW-Authenticate":CHALLENGE})
    try:
        async with auth_slots:
            await asyncio.to_thread(authenticate,auth[7:])
    except Exception:
        LOG.warning("oauth_denied")
        return await respond(scope,receive,send,401,{"error":"invalid access token"},
                             {"WWW-Authenticate":CHALLENGE+', error="invalid_token"'})
    if scope["method"]=="POST":
        # Bounded buffered body, also covers chunked requests.
        body=bytearray()
        while True:
            msg=await receive()
            if msg["type"]=="http.disconnect":return
            body.extend(msg.get("body",b""))
            if len(body)>65536:
                return await respond(scope,receive,send,413,{"error":"body too large"})
            if not msg.get("more_body",False):break
        original=receive
        delivered=False
        async def replay():
            nonlocal delivered
            if delivered:return await original()
            delivered=True
            return {"type":"http.request","body":bytes(body),"more_body":False}
        receive=replay
    return await downstream(scope,receive,send)
