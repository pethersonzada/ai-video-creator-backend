"""Select exact source-only release after a separate owner approval. No code execution."""
import fcntl,json,secrets,time
import release_control as r
from operations import UNITS

def canonical(p):
    return json.dumps(r.validate_plan(p),sort_keys=True,separators=(",",":")).encode()

def check_baseline(p):
    r.require(r.matches(r.snapshot(r.current_dir(),p),p,"before"),"Candidate baseline differs")

def prepare(state,manifest):
    r.require(isinstance(manifest,str) and len(manifest.encode())<=12000,"Manifest exceeds bound")
    p=r.validate_plan(json.loads(manifest))
    check_baseline(p)
    _,previous=r.plan()
    raw=canonical(p)
    phrase="CONFIRM select_release "+secrets.token_hex(16)
    record={"manifest":p,"digest":r.digest(raw),"previous":previous,"confirmation":phrase,"expires":int(time.time())+300}
    r.atomic(state/"pending-selection.json",canonical_record(record))
    return {"operation":"select_release","revision":p["revision"],"workflow_run":p["run_id"],"files":p["files"],"guards":p["guards"],"plan_sha256":record["digest"],"confirmation":phrase,"expires_in_seconds":300,"requires_explicit_owner_approval":True,"effect":"Select manifest only. Separate deploy approval required. Previous manifest archived; historical rollback not exposed."}

def canonical_record(value):
    return json.dumps(value,sort_keys=True,separators=(",",":")).encode()

def confirm(state,confirmation,unit):
    # Use same global lock order as local control installer: operations then tickets.
    with open("/run/lock/ai-video-ops.lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with (state/"ticket.lock").open("a") as ticket:
            fcntl.flock(ticket,fcntl.LOCK_EX|fcntl.LOCK_NB)
            for name in UNITS.values():
                r.require(unit(name).get("ActiveState") in ("inactive","failed"),"Maintenance active")
            pending=state/"pending-selection.json"
            rec=json.loads(r.secure_read(pending,20000))
            r.require(type(rec["expires"]) is int and rec["expires"]>=time.time() and isinstance(confirmation,str) and secrets.compare_digest(rec["confirmation"],confirmation),"Selection confirmation expired or invalid")
            p=r.validate_plan(rec["manifest"])
            raw=canonical(p)
            old,previous=r.plan()
            r.require(previous==rec["previous"] and r.digest(raw)==rec["digest"],"Plan changed")
            check_baseline(p)
            # Refuse to overwrite recovery state from an existing deployment of this revision.
            r.require(not (r.BACKUPS/("mcp-release-"+p["revision"])).exists(),"Revision recovery journal already exists")
            archive=state/("manifest-"+previous+".json")
            if not archive.exists():r.atomic(archive,canonical(old))
            pending.unlink()
            r.atomic(state/"selected-release.json",raw)
            return {"selected":True,"revision":p["revision"],"plan_sha256":r.digest(raw),"deployed":False,"requires_separate_deployment_approval":True}
