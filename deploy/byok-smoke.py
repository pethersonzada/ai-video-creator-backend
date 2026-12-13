"""Real isolated local API smoke; no inference or external provider calls."""
import json, os, secrets, sys, time
from urllib.request import Request,urlopen
from urllib.error import HTTPError
env=dict(x.rstrip("\n").split("=",1) for x in open(sys.argv[1]) if "=" in x)
legacy_count=int(sys.argv[2])
base="http://127.0.0.1:8092"
def call(path,expected,body=None,token=None,origin=None):
    headers={}
    if token:headers["Authorization"]="Bearer "+token
    if body is not None:headers["Content-Type"]="application/json"
    if origin:headers["Origin"]=origin
    req=Request(base+path,headers=headers,data=None if body is None else json.dumps(body).encode())
    try:r=urlopen(req,timeout=12)
    except HTTPError as e:r=e
    with r:
        data=json.loads(r.read())
        if r.status!=expected:raise RuntimeError(f"{path}: HTTP {r.status}, esperado {expected}")
        if path.startswith("/api/"):assert r.headers.get("Cache-Control")=="no-store"
        return data
assert call("/health",200)["status"]=="ok"
assert call("/ready",200)["status"]=="ready"
call("/api/projects",401,token=env["OWNER_TOKEN"])
pa=secrets.token_urlsafe(24);pb=secrets.token_urlsafe(24)
a=call("/api/auth/register",201,{"username":"smoke_a","password":pa,"invite":env["BYOK_BOOTSTRAP_TOKEN"]})["token"]
assert len(call("/api/projects",200,token=a))==min(legacy_count,50)
invite=call("/api/auth/invite",200,{},a)["invite"]
b=call("/api/auth/register",201,{"username":"smoke_b","password":pb,"invite":invite})["token"]
call("/api/auth/register",403,{"username":"smoke_c","password":pb,"invite":invite})
assert call("/api/projects",200,token=b)==[]
board={"title":"Isolated smoke","scenes":[{"lines":["A porta abriu."]},{"lines":["Ela entrou."]}]}
p=call("/api/projects",201,{"title":"Isolated smoke","storyboard":board},a)["id"]
call("/api/projects/"+str(p),404,token=b)
assert call("/api/projects/"+str(p),200,token=a)["storyboard"]==board
job=call("/api/jobs",202,{"provider":"assisted","storyboard":board},a)["id"]
call("/api/jobs/"+job,404,token=b)
call("/api/jobs/"+job+"/cancel",404,{},b)
for _ in range(50):
    r=call("/api/jobs/"+job,200,token=a)
    if r["status"]=="succeeded":break
    time.sleep(.15)
else:raise RuntimeError("Fila nao concluiu")
assert r["result"]==board
fake="local-disabled-test-"+secrets.token_hex(12)
config={"key":fake,"models":["openai/gpt-oss-120b:free"],"enabled":False}
call("/api/ai/providers/openrouter",200,config,a)
assert "openrouter" in [x["id"] for x in call("/api/ai/providers",200,token=a)["providers"] if x.get("configured")]
assert not any(x.get("configured") for x in call("/api/ai/providers",200,token=b)["providers"])
assert fake not in json.dumps(call("/api/ai/providers",200,token=a))
call("/api/ai/providers/openrouter",422,{"key":fake,"models":["openai/gpt-oss-120b"]},a)
call("/api/ai/providers/openrouter",200,{**config,"key":"local-disabled-replacement-"+secrets.token_hex(12)},a)
call("/api/ai/providers/openrouter/remove",200,{},a)
assert call("/api/ai/usage",200,token=a)==[]
call("/api/auth/login",403,{"username":"smoke_a","password":pa},origin="https://invalid.example")
new=call("/api/auth/login",200,{"username":"smoke_a","password":pa})["token"]
call("/api/auth/logout",200,{},new)
call("/api/projects",401,token=new)
print("PASS: restored legacy projects, invite single use, isolated accounts/projects/jobs/credentials, persistent queue, paid model rejection, origin guard, logout; no external inference.")
