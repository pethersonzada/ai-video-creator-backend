#!/usr/bin/env bash
# Read-only with respect to remote repositories. No credential values in stdout/artifacts.
set -euo pipefail
umask 077
repo="$(git -C "${1:?repo}" rev-parse --absolute-git-dir)"
report="$(realpath -m "${2:?metadata report path}")"
mkdir -p "$(dirname "$report")"
scratch="$(mktemp -d)"
trap 'rm -rf -- "$scratch"' EXIT
if [ "$(git --git-dir="$repo" rev-parse --is-shallow-repository)" != false ]; then
  echo "Refusing shallow history audit" >&2; exit 2
fi
git --git-dir="$repo" rev-list --objects --all > "$scratch/objects"
# Git bundles can conceal commits not reachable from the outer repository.
# Expand each distinct tracked bundle into local archive refs; never execute its contents.
python3 - "$repo" "$scratch" <<'PY'
import pathlib, re, subprocess, sys
repo, root = sys.argv[1:]
def git(*args):
    return subprocess.check_output(["git", "--git-dir="+repo, *args], stderr=subprocess.DEVNULL)
seen=set()
for line in pathlib.Path(root,"objects").read_text(errors="replace").splitlines():
    sha,sep,name=line.partition(" ")
    if not sep or not name.lower().endswith(".bundle") or sha in seen:continue
    if not re.fullmatch("[0-9a-f]{40,64}",sha):raise SystemExit("Invalid object ID")
    seen.add(sha)
    bundle=pathlib.Path(root,sha+".bundle")
    bundle.write_bytes(git("cat-file","blob",sha))
    heads=git("bundle","list-heads",str(bundle)).decode().splitlines()
    if not heads:raise SystemExit("Empty tracked Git bundle")
    for i,head in enumerate(heads):
        commit=head.split(" ",1)[0]
        if not re.fullmatch("[0-9a-f]{40,64}",commit):raise SystemExit("Invalid bundle ref")
        subprocess.run(["git","--git-dir="+repo,"fetch","--no-tags",str(bundle),
                        commit+":refs/heads/archive/bundles/"+sha+"/"+str(i)],
                       check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    bundle.unlink()
print("Tracked Git bundles inspected:",len(seen))
PY
git --git-dir="$repo" rev-list --objects --all > "$scratch/objects"
git --git-dir="$repo" for-each-ref --format='%(refname) %(objectname)' > "$scratch/refs"
git --git-dir="$repo" rev-list --all --count > "$scratch/commits"
# The repository's own allowlist must not suppress findings during migration.
printf '[extend]\nuseDefault = true\n' > "$scratch/scan.toml"
: > "$scratch/empty.ignore"
set +e
GITLEAKS_CONFIG="$scratch/scan.toml" gitleaks git --config "$scratch/scan.toml" --gitleaks-ignore-path "$scratch/empty.ignore" --ignore-gitleaks-allow --redact=100 --no-banner --log-level error --exit-code 23 --max-archive-depth 2 --max-decode-depth 2 --log-opts="--all --full-history" --report-format json --report-path "$scratch/findings.json" "$repo" >"$scratch/scan.log" 2>&1
rc=$?
set -e
python3 - "$scratch" "$report" "$rc" <<'PY'
import json, pathlib, re, sys
root=pathlib.Path(sys.argv[1]);out=pathlib.Path(sys.argv[2]);rc=int(sys.argv[3])
def safe(value):
    value=str(value or "")
    return value if len(value)<=300 and re.fullmatch(r"[A-Za-z0-9_./ @:+-]*",value) else "<redacted>"
sensitive=re.compile(r"(^|/)([.]env($|[.])|kaggle[.]json$|credentials[.]json$|service.?account.*[.]json$|id_rsa($|[.])|id_ed25519($|[.])|[.](npmrc|netrc|pypirc|pgpass)$|[^/]*[.](pem|key|p12|pfx|jks|keystore|bundle)$)",re.I)
paths=sorted({(line.partition(" ")[0],safe(line.partition(" ")[2])) for line in (root/"objects").read_text(errors="replace").splitlines() if sensitive.search(line.partition(" ")[2])})
raw=root/"findings.json"
findings=json.loads(raw.read_text()) if raw.is_file() else []
if not isinstance(findings,list):raise SystemExit("Unexpected audit report")
metadata=[{"rule":safe(f.get("RuleID")),"file":safe(f.get("File")),"commit":safe(f.get("Commit")),"line":f.get("StartLine")} for f in findings]
summary={"status":"clean" if rc==0 and not findings else "findings" if rc==23 and findings else "scanner_error",
         "commits":int((root/"commits").read_text()),"refs":len((root/"refs").read_text().splitlines()),
         "sensitive_path_objects":[{"blob":s,"path":p} for s,p in paths],"findings":metadata}
out.write_text(json.dumps(summary,indent=2)+"\n")
print(json.dumps({"status":summary["status"],"commits":summary["commits"],"refs":summary["refs"],"sensitive_path_objects":len(paths),"findings":len(findings)}))
if summary["status"]!="clean":raise SystemExit(1)
PY
