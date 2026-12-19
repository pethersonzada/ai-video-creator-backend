"""Fixed systemd launcher, runs as ai-video only, never as root."""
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
