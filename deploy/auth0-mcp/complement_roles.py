"""Closed role assets for the operator-only complement installer.

No runtime loading of caller-controlled code. A role is installable only when
its separately tested unit and payload bytes appear in the pinned manifest.
"""
import json
import re
from pathlib import Path

# Do not provision production restoration, firewall or Caddy mutation as part
# of the audiovisual complement. Existing legacy deploy/rollback remain.
REQUIRED_ROLES = frozenset({
    "worker_start", "worker_stop", "worker_restart", "package_upgrade",
    "worker_release", "worker_revert", "migration", "restore_rehearsal",
    "publish_android", "job_generate", "job_cancel", "job_resume",
    "project_apply", "project_restore",
})
IMPLEMENTED_ROLES = frozenset({"restore_rehearsal","worker_start","worker_stop","worker_restart","package_upgrade","job_generate","job_cancel","job_resume","publish_android"})

def unit_name(role):
    if role not in REQUIRED_ROLES:
        raise ValueError("role not in complement")
    return "avc-reviewed-" + role.replace("_", "-") + ".service"

def asset_names(role):
    return role + ".payload", unit_name(role)

def validate_complete(hashes, roles=REQUIRED_ROLES):
    if set(roles) != set(REQUIRED_ROLES):
        raise ValueError("incomplete complement roles")
    for role in sorted(roles):
        for name in asset_names(role):
            if not isinstance(hashes.get(name),str) or not re.fullmatch("[a-f0-9]{64}",hashes[name]):
                raise ValueError("missing immutable role asset: "+name)
    return tuple(sorted(roles))

def manifest(role, revision, hashes, expires):
    payload,unit=asset_names(role)
    if not re.fullmatch("[a-f0-9]{40}",revision) or type(expires) is not int:
        raise ValueError("revision or expiration")
    return {"role":role,"revision":revision,"unit_sha256":hashes[unit],
            "artifact_sha256":hashes[payload],"expires":expires}

def verify_unit(role, stage):
    payload, unit = asset_names(role)
    data=(Path(stage)/unit).read_text()
    expected="ExecStart=/usr/bin/python3 -I /etc/avc-auth0-mcp/reviewed/"+payload
    if data.splitlines().count(expected)!=1 or sum(line.strip().startswith("ExecStart") for line in data.splitlines())!=1 or "Type=oneshot" not in data.splitlines():
        raise ValueError("unexpected systemd command")
