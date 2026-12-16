"""AVC OAuth identity policy and isolated file probe; no MCP SDK dependency."""
import datetime,json,os,re,secrets,socket,tempfile
from pathlib import Path
import jwt
from jwt import PyJWKClient

HOST="137-131-243-114.sslip.io"
RESOURCE="https://"+HOST+"/infra/mcp"
META="/.well-known/oauth-protected-resource/infra/mcp"
ISSUER="https://petherson-cloud.us.auth0.com/"
READ="infra:read"
PROBE="infra:files"
SCOPES=frozenset("infra:read infra:backup infra:files infra:deploy infra:services infra:database infra:packages infra:network infra:security infra:system infra:restore".split())
CLIENT=os.environ.get("AVC_AUTH0_CLIENT_ID","")
OWNER=os.environ.get("AVC_AUTH0_OWNER_SUB","")
if not re.fullmatch(r"[A-Za-z0-9_-]{16,128}",CLIENT):
    raise RuntimeError("Configure exclusive Auth0 client ID")
if not re.fullmatch(r"auth0\|[A-Za-z0-9_-]{8,128}",OWNER):
    raise RuntimeError("Configure authorized database user subject")
if socket.gethostname()!="instance-hunter-amd-84a37a26" and os.environ.get("AVC_MCP_TEST")!="1":
    raise RuntimeError("Wrong server")
JWKS=PyJWKClient(ISSUER+".well-known/jwks.json",timeout=4,lifespan=300)

def verify_claims(token,key):
    h=jwt.get_unverified_header(token)
    if h.get("alg")!="RS256" or h.get("typ") not in ("JWT","at+jwt","application/at+jwt"):
        raise ValueError("Unexpected token type")
    d=jwt.decode(token,key,algorithms=["RS256"],issuer=ISSUER,audience=RESOURCE,
                 options={"require":["iss","aud","sub","iat","exp"]},leeway=5)
    aud=d["aud"] if isinstance(d["aud"],list) else [d["aud"]]
    if RESOURCE not in aud or not set(aud)<={RESOURCE,ISSUER+"userinfo"}:
        raise ValueError("Unexpected audience")
    if d["sub"]!=OWNER or d.get("gty")=="client-credentials":
        raise ValueError("Wrong identity")
    ids=[d[k] for k in ("azp","client_id") if k in d]
    if not ids or any(v!=CLIENT for v in ids):
        raise ValueError("Wrong client")
    scope=d.get("scope","")
    if not isinstance(scope,str) or READ not in scope.split():
        raise ValueError("Missing required scope")
    return frozenset(scope.split()) & SCOPES

def authenticate(token):
    if len(token)>16384 or token.count(".")!=2:
        raise ValueError("JWT required")
    h=jwt.get_unverified_header(token)
    if h.get("alg")!="RS256" or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}",h.get("kid","")):
        raise ValueError("Invalid key header")
    # Unverified claims are used only to reject unrelated tokens early.
    d=jwt.decode(token,options={"verify_signature":False})
    if d.get("iss")!=ISSUER or d.get("sub")!=OWNER:
        raise ValueError("Unrelated token")
    return verify_claims(token,JWKS.get_signing_key_from_jwt(token).key)

def write_probe_at(state):
    # Fixed isolated path, no caller-supplied filenames. Atomic create/read.
    nonce=secrets.token_hex(16)
    payload={"nonce":nonce,"utc":datetime.datetime.now(datetime.timezone.utc).isoformat()}
    fd,path=tempfile.mkstemp(prefix=".probe-",dir=state)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(payload,f);f.flush();os.fsync(f.fileno())
        final=state/"write-probe.json"
        os.replace(path,final)
        readback=json.loads(final.read_text())
        if readback!=payload:raise RuntimeError("Probe readback mismatch")
        return {"created_and_read":True,"path":str(final),"nonce":nonce,"utc":payload["utc"]}
    finally:
        if os.path.exists(path):os.unlink(path)

