"""Root wrapper only verifies approval, then executes the task as ai-video."""
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import uuid

HOST="instance-hunter-amd-84a37a26"
BASE=Path("/opt/avc-auth0-mcp")
OWNER=Path("/etc/avc-auth0-mcp/reviewed/render-owner.uuid")
BODY=Path("/etc/avc-auth0-mcp/reviewed/render_action_body.py")
ENV={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","HOME":"/nonexistent","LC_ALL":"C"}

def main(role):
    if os.geteuid()!=0 or os.uname().nodename!=HOST or len(sys.argv)!=1:raise ValueError("host")
    sys.path.insert(0,str(BASE))
    import maintenance_v2 as v
    from release_control import secure_read,current_dir
    with open("/run/lock/ai-video-ops.lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        params=v.consume_parameters(role,lambda *args:subprocess.run(args,env=ENV,cwd="/",stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=10).stdout.decode())
        if OWNER.resolve()!=OWNER or BODY.resolve()!=BODY:raise ValueError("symlink")
        owner=secure_read(OWNER,100).decode().strip()
        if str(uuid.UUID(owner))!=owner:raise ValueError("owner")
        # The body is embedded in each payload by the build, not read from a
        # mutable application directory. Only the unprivileged process imports app modules.
        current=current_dir()
        python=current/".venv/bin/python"
        if not python.is_file():raise ValueError("runtime")
        env={**ENV,"DATABASE_URL":os.environ["DATABASE_URL"]}
        subprocess.run(["/usr/sbin/runuser","-u","ai-video","--",str(python),"-I","-c",CHILD],
            input=json.dumps({"role":role,"parameters":params,"account":owner}).encode(),cwd="/",env=env,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=35,check=True)
