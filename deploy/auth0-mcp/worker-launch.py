"""Fixed systemd launcher, runs as ai-video only, never as root."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat

BASE=Path("/opt/avc-render")
ROOT=Path("/var/lib/ai-video-creator/render")

def selection():
    p=BASE/"selection.json"
    st=p.lstat()
    if os.geteuid()==0 or p.resolve()!=p or st.st_uid!=0 or st.st_mode&0o022 or st.st_size>4096:
        raise RuntimeError("selection")
    entry=json.loads(p.read_text())["current"]
    if not entry or not re.fullmatch("[a-f0-9]{40}",entry["revision"]):raise RuntimeError("release unavailable")
    release=BASE/"releases"/entry["revision"]
    if release.resolve()!=release or release.stat().st_uid!=0 or release.stat().st_mode&0o022:
        raise RuntimeError("release")
    manifest=release/"review.json"
    ms=manifest.lstat()
    if manifest.is_symlink() or ms.st_uid!=0 or ms.st_mode&0o022 or not stat.S_ISREG(ms.st_mode) or ms.st_size>262144:
        raise RuntimeError("manifest")
    raw=manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=entry["manifest_sha256"]:raise RuntimeError("manifest integrity")
    reviewed=json.loads(raw)
    if set(reviewed)!={"revision","files"} or reviewed["revision"]!=entry["revision"] or not isinstance(reviewed["files"],dict):
        raise RuntimeError("manifest schema")
    actual=set()
    for p in release.rglob("*"):
        st=p.lstat()
        if p.is_symlink() or st.st_uid!=0 or st.st_mode&0o022:raise RuntimeError("release ownership")
        if p.is_dir():continue
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1:raise RuntimeError("release file")
        name=p.relative_to(release).as_posix()
        if name=="review.json":continue
        actual.add(name)
        if len(actual)>20000 or st.st_size>2*1024**3:raise RuntimeError("release size")
        h=hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda:f.read(1024*1024),b""):h.update(chunk)
        if reviewed["files"].get(name)!=h.hexdigest():raise RuntimeError("release checksum")
    if actual!=set(reviewed["files"]):raise RuntimeError("release incomplete")
    return release

def main():
    release=selection()
    # 1 GiB control-plane VM is not sufficient for known Atelier/Kokoro peaks.
    # Refuse rather than destabilize production. An approved smaller engine
    # must demonstrate resource feasibility before lowering this ceiling.
    available=next(int(s.split()[1]) for s in Path("/proc/meminfo").read_text().splitlines() if s.startswith("MemAvailable:"))
    if available<384*1024:raise RuntimeError("insufficient memory")
    py=release/"runtime/bin/python"
    args=[str(py),str(release/"backend/render_service.py"),"--root",str(ROOT),"--checkout",str(release/"frontend"),
          "--assets",str(release/"assets"),"--python",str(py),"--node","/usr/bin/node"]
    os.execve(py,args,{"PATH":"/usr/bin:/bin","HOME":"/nonexistent","LC_ALL":"C.UTF-8","PYTHONDONTWRITEBYTECODE":"1"})
if __name__=="__main__":main()
