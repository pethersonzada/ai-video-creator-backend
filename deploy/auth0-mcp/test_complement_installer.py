"""Disposable runner only, no real system commands or production paths."""
import hashlib, importlib.util, os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
spec=importlib.util.spec_from_file_location("complement","install-complement.py")
i=importlib.util.module_from_spec(spec);spec.loader.exec_module(i)

@unittest.skipUnless(os.geteuid()==0 and os.environ.get("GITHUB_ACTIONS")=="true","isolated root runner only")
class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup)
        root=Path(self.t.name)
        self.stage=root/"stage";self.stage.mkdir()
        self.backup=root/"backup";self.backup.mkdir(mode=0o700)
        self.dest=root/"dest";self.dest.mkdir()
        self.trust=root/"trust";self.trust.mkdir()
        self.system=root/"system";self.system.mkdir()
        old={};new={}
        for n in i.CHANGES:
            (self.dest/n).write_bytes(("old:"+n).encode())
            (self.stage/n).write_bytes(("new:"+n).encode())
            old[n]=i.sha((self.dest/n).read_bytes());new[n]=i.sha((self.stage/n).read_bytes())
        for n in (name for role in i.ROLES for name in i.role_assets(role)):
            (self.stage/n).write_bytes(("new:"+n).encode());new[n]=i.sha((self.stage/n).read_bytes())
        extra={"worker-launch.py":self.dest,"ai-video-worker.service":self.system}
        for n in extra:
            (self.stage/n).write_bytes(("new:"+n).encode());new[n]=i.sha((self.stage/n).read_bytes())
        for n in i.GUARD_ASSETS:new[n]="a"*64
        self.old=old
        for key,val in {"DEST":self.dest,"TRUST":self.trust,"SYSTEM":self.system,"BEFORE":old,"AFTER":new,"EXTRA":extra}.items():
            p=patch.object(i,key,val);p.start();self.addCleanup(p.stop)
        def fake(*args,**kw):
            if args[:2]==("systemctl","show"):
                return "FragmentPath="+str(self.system/args[2])+"\nDropInPaths=\nNeedDaemonReload=no\nType=oneshot\nLoadState=loaded"
            return ""
        for key,val in {"run":fake,"idle":lambda:None,"account":lambda:None,"initialize_data":lambda:None,"ready":lambda:None}.items():
            p=patch.object(i,key,val);p.start();self.addCleanup(p.stop)
        p=patch.object(i.signal,"signal");p.start();self.addCleanup(p.stop)
    def test_apply_and_manual_restore(self):
        i.apply(self.stage,self.backup)
        for role in i.ROLES:
            payload,unit=i.role_assets(role)
            self.assertTrue((self.trust/(role+".json")).exists())
            self.assertTrue((self.system/unit).exists())
        i.restore(self.backup)
        i.verify(self.dest,self.old)
        for role in i.ROLES:
            payload,unit=i.role_assets(role)
            self.assertFalse((self.trust/(role+".json")).exists())
            self.assertFalse((self.system/unit).exists())
    def test_recovery_before_backup_finished(self):
        (self.backup/i.CHANGES[0]).write_bytes(b"partial")
        i.recover(self.backup)
        i.verify(self.dest,self.old)
    def test_recovery_after_sigkill(self):
        import signal
        pid=os.fork()
        if pid==0:
            # the child dies immediately after a real atomic file replacement
            original=i.replace
            def killed(src,dst):
                original(src,dst)
                if dst==self.dest/i.CHANGES[0]:os.kill(os.getpid(),signal.SIGKILL)
            i.replace=killed
            i.apply(self.stage,self.backup)
            os._exit(2)
        _,status=os.waitpid(pid,0)
        self.assertTrue(os.WIFSIGNALED(status))
        self.assertEqual(os.WTERMSIG(status),signal.SIGKILL)
        i.recover(self.backup)
        i.verify(self.dest,self.old)
    def test_failed_readiness_rolls_back(self):
        with patch.object(i,"ready",side_effect=[RuntimeError("fixture failure"),None]):
            with self.assertRaises(RuntimeError):i.apply(self.stage,self.backup)
        i.verify(self.dest,self.old)
        for role in i.ROLES:
            payload,unit=i.role_assets(role)
            self.assertFalse((self.trust/payload).exists())
            self.assertFalse((self.system/unit).exists())
    def test_third_party_source_change_refused(self):
        i.apply(self.stage,self.backup)
        (self.dest/i.CHANGES[0]).write_bytes(b"foreign")
        with self.assertRaises(RuntimeError):i.restore(self.backup)
        self.assertEqual((self.dest/i.CHANGES[0]).read_bytes(),b"foreign")
    def test_incomplete_manifest_refused_before_changes(self):
        payload,unit=i.role_assets(i.ROLES[-1])
        del i.AFTER[payload]
        with self.assertRaisesRegex(RuntimeError,"Incomplete role manifest"):
            i.apply(self.stage,self.backup)
        self.assertFalse(list(self.trust.iterdir()))
        self.assertFalse(list(self.system.iterdir()))
        i.verify(self.dest,self.old)
if __name__=="__main__":unittest.main()

