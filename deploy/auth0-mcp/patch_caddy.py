"""Add disjoint MCP route to the existing root-owned Caddyfile; no proxy migration."""
import pathlib,re,sys
HOST="137-131-243-114.sslip.io"
MARK="@avc_infra_mcp"
BLOCK="\n    @avc_infra_mcp path /infra/mcp /.well-known/oauth-protected-resource/infra/mcp /.well-known/oauth-protected-resource\n    handle @avc_infra_mcp {\n        reverse_proxy 127.0.0.1:8093\n    }\n"
def patch(text):
    pattern=r"(?m)^([ \t]*"+re.escape(HOST)+r"[ \t]*\{)[ \t]*(?:#[^\n]*)?$"
    matches=list(re.finditer(pattern,text))
    if len(matches)!=1 or MARK in text or "/infra/mcp" in text or "oauth-protected-resource" in text or "log_credentials" in text or "8093" in text:
        raise ValueError("ambiguous or conflicting Caddy configuration")
    m=matches[0]
    return text[:m.end()]+BLOCK+text[m.end():]
if __name__=="__main__":
    try:
        p=pathlib.Path(sys.argv[2])
        text=patch(p.read_text())
        if sys.argv[1]=="--stage":pathlib.Path(sys.argv[3]).write_text(text)
        elif sys.argv[1]!="--check":raise ValueError("invalid mode")
    except Exception as e:
        print("Caddy preflight rejected: "+type(e).__name__,file=sys.stderr);sys.exit(1)
