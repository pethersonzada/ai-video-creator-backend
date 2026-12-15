"""Locate exactly one loaded AVC HTTPS vhost; fail closed on ambiguity."""
import os,pathlib,re,stat,subprocess,sys

HOST="137-131-243-114.sslip.io"
INCLUDE="/etc/avc-auth0-mcp/nginx-mcp.conf"
TOKEN=re.compile(r'''#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[{};]|[^\s{};#'"]+''')

def value(s):
    return s[1:-1] if len(s)>1 and s[0]==s[-1] and s[0] in "\"'" else s

def find_block(text):
    tokens=[(value(m.group()),m.start(),m.end()) for m in TOKEN.finditer(text) if not m.group().startswith("#")]
    matches=[]
    for i in range(len(tokens)-1):
        if tokens[i][0]!="server" or tokens[i+1][0]!="{":continue
        depth=1;j=i+2;directives=[];words=[]
        while j<len(tokens) and depth:
            token=tokens[j][0]
            if token=="{":
                if depth==1:words=[]
                depth+=1
            elif token=="}":
                depth-=1
                if depth==1:words=[]
            elif depth==1:
                if token==";":directives.append(words);words=[]
                else:words.append(token)
            j+=1
        if depth:raise ValueError("unbalanced nginx block")
        has_name=any(d and d[0]=="server_name" and HOST in d[1:] for d in directives)
        has_ssl=any(d and d[0]=="listen" and len(d)>=2 and (d[1]=="443" or d[1].endswith(":443")) and "ssl" in d[2:] for d in directives)
        if has_name and has_ssl:
            start=tokens[i+1][2];end=tokens[j-1][1]
            if "/infra/mcp" in text[start:end] or "oauth-protected-resource" in text[start:end] or INCLUDE in text[start:end]:
                raise ValueError("MCP route already present")
            matches.append(start)
    return matches

def safe_file(path):
    p=pathlib.Path(path).resolve(strict=True)
    if not p.is_relative_to("/etc/nginx"):return None
    st=p.stat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_mode&0o022:return None
    return p

def locate():
    res=subprocess.run(["/usr/sbin/nginx","-T"],capture_output=True,timeout=12,check=True,text=True)
    paths=set(re.findall(r"^# configuration file (.+):$",res.stdout,re.M))
    candidates=[]
    for path in paths:
        p=safe_file(path)
        if p is None:continue
        text=p.read_text()
        for offset in find_block(text):candidates.append((p,offset,text))
    if len(candidates)!=1:raise ValueError("expected exactly one active AVC HTTPS vhost")
    return candidates[0]

if __name__=="__main__":
    try:
        p,offset,text=locate()
        if len(sys.argv)==2 and sys.argv[1]=="--locate":
            print(p)
        elif len(sys.argv)==3 and sys.argv[1]=="--stage":
            pathlib.Path(sys.argv[2]).write_text(text[:offset]+"\n    include "+INCLUDE+";\n"+text[offset:])
            print(p)
        else:sys.exit(2)
    except Exception as e:
        print("Nginx preflight rejected: "+type(e).__name__,file=sys.stderr);sys.exit(1)
