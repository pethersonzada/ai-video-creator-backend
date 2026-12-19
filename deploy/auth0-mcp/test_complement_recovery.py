"""Root-owned fixture, offline recovery simulates startup without touching systemd."""
import json
import os
from pathlib import Path
import signal
import tempfile
import unittest
from unittest.mock import patch
import complement_recovery as r

@unittest.skipUnless(os.geteuid()==0 and os.environ.get("GITHUB_ACTIONS")=="true","root-owned isolated fixtures")
class RecoveryTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        root=Path(t.name)
        self.dest=root/"dest";self.trust=root/"trust";self.system=root/"system";self.backups=root/"backups";self.control=root/"control"
        for p in (self.dest,self.trust,self.system,self.backups,self.control):p.mkdir()
        self.rev="a"*40;self.j=self.backups/("complement-"+self.rev);self.j.mkdir()
        self.before={n:r.digest(("old:"+n).encode()) for n in r.CHANGES}
        self.after={n:r.digest(("new:"+n).encode()) for n in r.expected_names()}
        self.plan={"revision":self.rev,"before":self.before,"after":self.after}
        (self.control/"plan.json").write_text(json.dumps(self.plan))
        for n in r.CHANGES:
            (self.dest/n).write_bytes(("old:"+n).encode())
        for n,v in {"DEST":self.dest,"TRUST":self.trust,"SYSTEM":self.system,"BACKUPS":self.backups,"CONTROL":self.control,"LOCK":root/"lock","run":lambda *args:"inactive"}.items():
            p=patch.object(r,n,v);p.start();self.addCleanup(p.stop)
    def prepared(self):
        for n in r.CHANGES:(self.j/n).write_bytes((self.dest/n).read_bytes())
        (self.j/"PREPARED").write_text(self.rev+"\n")
    def test_unprepared(self):
        (self.j/r.CHANGES[0]).write_text("partial")
        self.assertEqual(r.recover(),"RECOVERED")
        self.assertTrue((self.j/"ROLLED_BACK").exists())
    def test_sigkill_and_new_boot(self):
        self.prepared()
        pid=os.fork()
        if pid==0:
            r.atomic(self.dest/r.CHANGES[0],("new:"+r.CHANGES[0]).encode())
            role=r.ROLES[0]
            r.atomic(self.trust/(role+".payload"),("new:"+role+".payload").encode())
            r.atomic(self.j/"START_ALLOWED",b"old-boot\n")
            os.kill(os.getpid(),signal.SIGKILL)
        _,status=os.waitpid(pid,0)
        self.assertTrue(os.WIFSIGNALED(status))
        self.assertEqual(r.recover(),"RECOVERED")
        self.assertEqual(r.recover(),"ROLLED_BACK")
        for n,h in self.before.items():self.assertEqual(r.digest((self.dest/n).read_bytes()),h)
        self.assertFalse(list(self.trust.iterdir()))
    def test_committed_not_reverted(self):
        self.prepared()
        (self.dest/r.CHANGES[0]).write_bytes(("new:"+r.CHANGES[0]).encode())
        (self.j/"COMMITTED").write_text(self.rev+"\n")
        self.assertEqual(r.recover(),"COMMITTED")
        self.assertEqual(r.digest((self.dest/r.CHANGES[0]).read_bytes()),self.after[r.CHANGES[0]])
    def test_third_party_refused(self):
        self.prepared()
        (self.dest/r.CHANGES[0]).write_text("foreign")
        with self.assertRaises(RuntimeError):r.recover()
        self.assertFalse((self.j/"ROLLED_BACK").exists())
    def test_corrupt_backup_refused(self):
        self.prepared();(self.j/r.CHANGES[0]).write_text("corrupt")
        with self.assertRaises(RuntimeError):r.recover()
    def test_lock_and_old_boot_refused(self):
        import fcntl
        self.prepared()
        (self.j/"START_ALLOWED").write_text("old-boot\n")
        with r.LOCK.open("a") as f:
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(RuntimeError):r.recover()
            (self.j/"START_ALLOWED").write_text(r.boot_id()+"\n")
            self.assertEqual(r.recover(),"INSTALLER_START")
if __name__=="__main__":unittest.main()
