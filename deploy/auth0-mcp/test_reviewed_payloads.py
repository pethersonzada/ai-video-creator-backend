import importlib.machinery
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

def module(name):
    loader=importlib.machinery.SourceFileLoader(name,name+".payload")
    spec=importlib.util.spec_from_loader(name,loader)
    m=importlib.util.module_from_spec(spec);loader.exec_module(m)
    return m

class PayloadTests(unittest.TestCase):
    def test_apt_rejects_upgrade_removal(self):
        m=module("package_upgrade")
        m.validate_simulation("Inst ffmpeg (1 Ubuntu:22.04 [amd64])\nConf ffmpeg (1 Ubuntu:22.04 [amd64])")
        for bad in ("Inst libc6 [1] (2 Ubuntu:22.04 [amd64])","Remv postgresql [14]"):
            with self.assertRaises(RuntimeError):m.validate_simulation(bad)
        self.assertEqual(m.PACKAGES,("ffmpeg","nodejs","npm","aapt"))
        self.assertIn("--no-remove",m.BASE);self.assertIn("--no-upgrade",m.BASE)
    def test_worker_fixed_identity(self):
        for role in ("worker_start","worker_stop","worker_restart"):
            m=module(role)
            with self.assertRaises(RuntimeError):m.validate("ssh")
            with tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)/"unit";p.write_text("fixture")
                with patch.object(m,"UNIT",p),patch.object(m,"run",return_value="User=root\n"):
                    with self.assertRaises(RuntimeError):m.validate("stop")
    def test_worker_refuses_oversized_memory(self):
        m=module("worker_start")
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"unit";p.write_text("fixture")
            # emulate trusted root-owned fixture metadata without elevated tests
            from types import SimpleNamespace
            original=Path.lstat
            def lstat(path):
                s=original(path)
                return SimpleNamespace(st_mode=s.st_mode,st_uid=0) if path==p else s
            raw=f"FragmentPath={p}\nDropInPaths=\nNeedDaemonReload=no\nLoadState=loaded\nUser=ai-video\nNoNewPrivileges=yes\nKillMode=control-group\nMemoryMax=infinity"
            with patch.object(m,"UNIT",p),patch.object(Path,"lstat",lstat),patch.object(Path,"resolve",return_value=p),patch.object(m,"run",return_value=raw):
                with self.assertRaises(RuntimeError):m.validate("stop")
if __name__=="__main__":unittest.main()
