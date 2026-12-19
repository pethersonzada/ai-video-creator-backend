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
    def test_deployment_phase_allowlisted(self):
        raw="\n".join(json.dumps({"MESSAGE":m,"__REALTIME_TIMESTAMP":"1000000"}) for m in ["Reviewed maintenance phase: backup_catalog","Reviewed maintenance phase: secret-token","Reviewed maintenance phase: backup_encrypt raw text"])
        with patch.object(b,"unit",return_value={"ActiveState":"failed"}),patch.object(b,"run",return_value=raw):
            out=b.read("operation_status")
        self.assertEqual(out["deployment_diagnostics"],[{"utc_epoch":1,"failure_phase":"backup_catalog"}])
class SmokePermissionsTests(unittest.TestCase):
    def test_private_umask_staging_is_readable(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            for n in ("operations.py","maintenance_v2.py","release_control.py"):(root/n).write_bytes(b"# helper")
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

import maintenance_v2 as v
from unittest.mock import Mock
class V2Tests(unittest.TestCase):
    def test_inventory(self):
        import server,policy
        names=set(server.TOOLS)|set(server.admin_tools.TOOL_NAMES)|set(server.update_tools.TOOL_NAMES)
        self.assertEqual(len(names),32+len(v.SCOPES)+2)
        self.assertEqual(len(policy.SCOPES),11)
        self.assertTrue(set(v.SCOPES.values())<=policy.SCOPES)
        self.assertTrue({"infra:"+x for x in v.ROLES.values()}<=policy.SCOPES)
    def test_db_only_fixed(self):
        for name in v.QUERIES:
            db=Mock(return_value=[])
            self.assertEqual(v.read(name,None,db,None),{"rows":[]})
            db.assert_called_once_with(v.QUERIES[name])
        with self.assertRaises(ValueError):v.read("sql",None,None,None)
    def test_redaction(self):
        run=Mock(return_value='{"MESSAGE":"RuntimeError: secret-token"}')
        out=v.read("incident_summary",run,None,None)
        self.assertNotIn("secret-token",str(out));self.assertIn("RuntimeError",str(out))
        self.assertNotIn("private",str(v.read("process_summary",Mock(return_value="2 8 1.0 private"),None,None)))
    def test_exports(self):
        with tempfile.TemporaryDirectory() as t:
            d=Path(t);(d/"private.mp4").write_bytes(b"abc")
            (d/"link.mp4").symlink_to(d/"private.mp4")
            x=v.inventory(d,(".mp4",))
            self.assertEqual(len(x["files"]),1);self.assertNotIn("private",str(x))
    def test_ci(self):
        r=dict(head_sha="a"*40,head_branch="infra/mcp-maintenance-v2",event="push",head_repository={"full_name":u.REPO},status="completed",conclusion="success",path=u.WORKFLOW,id=2)
        jobs={"total_count":1,"jobs":[{"name":"regression","conclusion":"success"}]}
        with patch.object(u,"WORKFLOW_SHA",u.digest(b"wf")),patch.object(u,"fetch",side_effect=[json.dumps({"workflow_runs":[r]}),b"wf",json.dumps(jobs)]):
            self.assertEqual(u.verify_ci("a"*40),2)
        for bad in ({"head_sha":"b"*40},{"conclusion":"failure"},{"event":"pull_request"},{"head_repository":{"full_name":"fork"}}):
            with patch.object(u,"fetch",return_value=json.dumps({"workflow_runs":[{**r,**bad}]})),self.assertRaises(RuntimeError):u.verify_ci("a"*40)
        with patch.object(u,"fetch",side_effect=[json.dumps({"workflow_runs":[r]}),b"altered"]),self.assertRaises(RuntimeError):u.verify_ci("a"*40)
    def test_scopes(self):
        for op,scope in {**v.SCOPES,**v.ROLES}.items():
            with patch.object(b,"authenticate",return_value={"infra:read"}),self.assertRaises(ValueError):
                b.handle(dict(token="fixture",kind="read" if op in v.SCOPES else "review_prepare",operation=op))
    def test_reviewed(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            trust=root/"reviewed";trust.mkdir()
            (trust/"worker_start.json").write_text("{}")
            with patch.object(v,"CONTROL",root),patch.object(v,"TRUST",trust),patch.object(v,"plan",return_value={"unit":"unit","expires":int(time.time())+60}),patch.object(v.release,"secure_read",side_effect=lambda p,n:p.read_bytes()):
                scopes={"infra:read","infra:restore"};run=Mock(return_value="inactive")
                q=dict(token="fixture",kind="review_prepare",operation="restore_production")
                with self.assertRaises(ValueError):v.reviewed({**q,"command":"cmd"},scopes,run)
                r=v.reviewed(q,scopes,run)
                e={**q,"kind":"review_execute","confirmation":r["confirmation"]}
                with self.assertRaises(ValueError):v.reviewed({**e,"confirmation":"invalid"},scopes,run)
                run.assert_not_called()
                self.assertTrue(v.reviewed(e,scopes,run)["accepted"])
                with self.assertRaises(FileNotFoundError):v.reviewed(e,scopes,run)
                run.assert_any_call("/usr/bin/systemctl","show","avc-reviewed-worker-start.service","-p","ActiveState","--value")
                run.assert_called_with("/usr/bin/systemctl","start","--no-block","unit")
    def test_reviewed_inaccessible_trust_fails_closed(self):
        # Reproduce the actual Python 3.10 PermissionError using a private
        # fixture, never the target's privileged directory.
        self.assertNotEqual(os.geteuid(),0,"Run regressions as an unprivileged user")
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);trust=root/"reviewed";trust.mkdir()
            (trust/"worker_start.json").write_text("{}")
            with patch.object(v,"CONTROL",root),patch.object(v,"TRUST",trust),patch.object(v,"plan",return_value={"unit":"unit","expires":int(time.time())+60}),patch.object(v.release,"secure_read",side_effect=lambda p,n:p.read_bytes()):
                scopes={"infra:read","infra:restore"};run=Mock(return_value="inactive")
                q=dict(token="fixture",kind="review_prepare",operation="restore_production")
                r=v.reviewed(q,scopes,run)
                e={**q,"kind":"review_execute","confirmation":r["confirmation"]}
                trust.chmod(0)
                try:
                    with self.assertRaises(PermissionError):v.reviewed(e,scopes,run)
                    run.assert_not_called()
                    self.assertTrue((root/"reviewed-pending.json").is_file())
                finally:trust.chmod(0o700)
    def test_role_absent(self):
        with self.assertRaises(ValueError):v.plan("../../bad",None)
        with tempfile.TemporaryDirectory() as t,patch.object(v,"TRUST",Path(t)/"absent"),self.assertRaises(FileNotFoundError):v.plan("worker_start",None)
    def test_smoke_real_import(self):
        import subprocess,sys
        def actual(argv,**kw):
            return subprocess.Popen([sys.executable,"-B","-c",argv[-1]],cwd=kw["cwd"],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        def run(argv,**kw):
            proc=actual(argv,**kw)
            out,err=proc.communicate(timeout=15)
            self.assertEqual(proc.returncode,0,err)
            return proc
        with patch.object(u,"ROOT",Path(__file__).resolve().parent),patch.object(u,"secure_read",side_effect=lambda p,n:p.read_bytes()),patch.object(u.subprocess,"run",side_effect=run):
            u.smoke(Path(__file__).with_name("admin_tools.py").read_bytes())
if __name__=="__main__":unittest.main()

