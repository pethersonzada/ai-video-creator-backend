"""Real fixture only, on disposable GitHub Actions runner. No Oracle credentials."""
import hashlib, importlib.machinery, importlib.util, json, os, subprocess, tempfile
from pathlib import Path
import release_control as r

def main():
    assert os.environ.get("GITHUB_ACTIONS")=="true" and os.geteuid()==0
    spec=importlib.util.spec_from_loader("rehearsal",importlib.machinery.SourceFileLoader("rehearsal","restore_rehearsal.payload"))
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    with tempfile.TemporaryDirectory(prefix="avc-test-",dir="/tmp") as tmp:
        root=Path(tmp);key=root/"key";key.write_text("synthetic CI passphrase only\n");key.chmod(0o600)
        # Actual deployment journal length, never real customer data.
        dest=root/("mcp-release-"+"a"*40);dest.mkdir(mode=0o700)
        r.BACKUP_KEY=key
        r.backup_database(dest)
        archive=dest/"ai_video.gpg"
        assert archive.stat().st_size>0
        m.BACKUP=archive;m.KEY=key;m.EXPECTED_BYTES=archive.stat().st_size;m.STATE=root
        # The fixture key parent.parent is /tmp (world-writable); use a
        # root-owned synthetic config directory matching production hierarchy.
        config=root/"etc";config.mkdir(mode=0o700)
        newkey=config/"key";key.rename(newkey);m.KEY=newkey
        m.rehearse()
        result=json.loads((root/"restore-rehearsal.json").read_text())
        assert result["status"]=="passed" and result["phase"]=="complete"
        assert result["archive_sha256"]==hashlib.sha256(archive.read_bytes()).hexdigest()
        # Corrupt ciphertext must fail before starting a restore.
        raw=archive.read_bytes();archive.write_bytes(raw[:-8]+b"\x00"*8)
        try:m.rehearse()
        except (RuntimeError,subprocess.SubprocessError):pass
        else:raise AssertionError("corruption accepted")
        result=json.loads((root/"restore-rehearsal.json").read_text())
        assert result["status"]=="failed" and result["phase"]=="decrypt", result
        print("PASS: encrypted pg_dump, authenticated decrypt, catalog, actual isolated restore, corruption refused")
if __name__=="__main__":main()
