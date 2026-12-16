import json,os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
os.environ["AVC_MCP_TEST"]="1"
os.environ["AVC_AUTH0_CLIENT_ID"]="fixture_client_id_123456789"
os.environ["AVC_AUTH0_OWNER_SUB"]="auth0|fixture_owner_12345678"
import adapter_update as u
import broker as b

class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name);self.state=root/"state";self.state.mkdir();self.root=root/"root";self.root.mkdir()
        self.old=b"# old adapter\n";self.new=b"# new adapter\n"
        (self.root/u.FILE).write_bytes(self.old)
        self.manifest={"revision":"a"*40,"before_sha256":u.digest(self.old),"after_sha256":u.digest(self.new)}
        self.stack=[patch.object(u,"STATE",self.state),patch.object(u,"ROOT",self.root),patch.object(u,"secure_read",side_effect=lambda p,limit:Path(p).read_bytes()),patch.object(u,"locked",side_effect=self._test_lock),patch.object(u,"active",return_value=False),patch.object(u,"download",return_value=self.new),patch.object(u,"run",return_value="inactive"),patch.object(u,"ready"),patch.object(u,"smoke")]
        from contextlib import ExitStack
        self.ctx=ExitStack();self.addCleanup(self.ctx.close)
        self.mocks=[self.ctx.enter_context(x) for x in self.stack]
    @staticmethod
    def _test_lock():
        from contextlib import nullcontext
        return nullcontext()
    def prepare(self):return u.prepare(json.dumps(self.manifest))
    def approve(self):
        t=self.prepare()
        return u.execute("update_adapter",t["confirmation"])
    def test_strict_fields(self):
        for invalid in ({**self.manifest,"path":"/etc/passwd"},{**self.manifest,"revision":"main"},{**self.manifest,"after_sha256":"f"}):
            with self.assertRaises(RuntimeError):u.prepare(json.dumps(invalid))
        self.mocks[5].assert_not_called()
    def test_wrong_hash(self):
        self.mocks[5].return_value=b"other"
        with self.assertRaises(RuntimeError):self.prepare()
    def test_wrong_and_expired_nonce(self):
        t=self.prepare()
        with self.assertRaises(RuntimeError):u.execute("rollback_adapter",t["confirmation"])
        with self.assertRaises(RuntimeError):u.execute("update_adapter","wrong")
        with patch.object(u.time,"time",return_value=time.time()+301):
            with self.assertRaises(RuntimeError):u.execute("update_adapter",t["confirmation"])
        self.mocks[6].assert_not_called()
    def test_duplicate_manifest_rejected(self):
        bad=json.dumps(self.manifest)[:-1]+',"revision":"'+("b"*40)+'"}'
        with self.assertRaises(RuntimeError):u.prepare(bad)
    def test_candidate_tampering_refused(self):
        t=self.prepare();(self.state/"candidate.py").write_bytes(b"tampered")
        with self.assertRaises(RuntimeError):u.execute("update_adapter",t["confirmation"])
    def test_approval_hash_changed(self):
        t=self.prepare()
        (self.root/u.FILE).write_bytes(b"changed")
        with self.assertRaises(RuntimeError):u.execute("update_adapter",t["confirmation"])
    def test_one_use_exact_apply_and_rollback(self):
        t=self.prepare();out=u.execute("update_adapter",t["confirmation"])
        self.assertTrue(out["accepted"]);self.assertFalse(out["completed"])
        with self.assertRaises(RuntimeError):u.execute("update_adapter",t["confirmation"])
        u.apply_locked()
        self.assertEqual(u.current(),self.new);self.assertFalse((self.state/"transaction.json").exists())
        t=u.prepare(rollback=True);u.execute("rollback_adapter",t["confirmation"]);u.apply_locked()
        self.assertEqual(u.current(),self.old)
    def test_failed_readiness_recovers_prior(self):
        self.approve()
        self.mocks[7].side_effect=[RuntimeError("failure"),None]
        with self.assertRaises(RuntimeError):u.apply_locked()
        self.assertEqual(u.current(),self.old)
        self.assertEqual(u.record("result.json")["status"],"rolled_back")
    def test_interrupted_swap_recovery(self):
        self.approve()
        p=u.record("approved.json");u.atomic(self.state/"prior.py",self.old);u.put("transaction.json",p);u.atomic(self.root/u.FILE,self.new,0o644)
        u.recover_locked()
        self.assertEqual(u.current(),self.old)
        self.assertFalse((self.state/"transaction.json").exists())
    def test_broker_scope_and_no_extra_fields(self):
        q={"token":"fixture","kind":"prepare_adapter","operation":"update_adapter","manifest":"{}"}
        with patch.object(b,"authenticate",return_value={"infra:read"}),patch.object(b.updater,"prepare") as fn:
            with self.assertRaises(ValueError):b.handle(q)
            fn.assert_not_called()
        with patch.object(b,"authenticate",return_value={"infra:read","infra:system"}),patch.object(b.updater,"prepare") as fn:
            with self.assertRaises(ValueError):b.handle({**q,"command":"anything"})
            fn.assert_not_called()
    def test_deployment_diagnostics_categorical(self):
        raw="\n".join(json.dumps({"MESSAGE":m,"__REALTIME_TIMESTAMP":"1000000"}) for m in ["Reviewed maintenance failed: CalledProcessError","password=do-not-return","Reviewed maintenance failed: secret"])
        with patch.object(b,"unit",return_value={"ActiveState":"failed"}),patch.object(b,"run",return_value=raw):
            out=b.read("operation_status")
        self.assertEqual(out["deployment_diagnostics"],[{"utc_epoch":1,"failure_category":"CalledProcessError"}])
class SmokePermissionsTests(unittest.TestCase):
    def test_private_umask_staging_is_readable(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            (root/"operations.py").write_bytes(b"# helper")
            def inspect(args, **kwargs):
                d=kwargs["cwd"]
                for name in ("admin_tools.py","operations.py"):
                    self.assertEqual((d/name).stat().st_mode & 0o777,0o644)
                return type("Result",(),{"returncode":0})()
            prior=os.umask(0o077)
            try:
                with patch.object(u,"ROOT",root),patch.object(u,"secure_read",side_effect=lambda p,limit:p.read_bytes()),patch.object(u.subprocess,"run",side_effect=inspect):
                    u.smoke(b"# candidate")
            finally:
                os.umask(prior)
if __name__=="__main__":unittest.main()

