import importlib.util,os,shutil,tempfile,unittest,json,re
from pathlib import Path
from unittest.mock import patch,Mock
spec=importlib.util.spec_from_file_location("bootstrap",Path(__file__).with_name("install-v2.py"))
i=importlib.util.module_from_spec(spec)
spec.loader.exec_module(i)
idle_real=i.idle
after_real=i.AFTER
class Bootstrap(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.d=Path(td.name);self.old=self.d/"old";self.new=self.d/"new";self.bak=self.d/"backup"
        for p in (self.old,self.new,self.bak):p.mkdir()
        for n in i.CHANGES:
            (self.new/n).write_bytes(("candidate:"+n).encode())
            if n in i.BEFORE:(self.old/n).write_bytes(("old:"+n).encode())
        def verify(root,hashes):
            for n in hashes:
                if n in i.CHANGES:self.assertEqual(i.sha((root/n).read_bytes()),hashes[n])
        before={n.name:i.sha(n.read_bytes()) for n in self.old.iterdir()}
        after={n.name:i.sha(n.read_bytes()) for n in self.new.iterdir()}
        self.run=Mock()
        for name,value in dict(DEST=self.old,BEFORE=before,AFTER=after,verify=verify,run=self.run,idle=Mock(),ready=Mock()).items():
            ctx=patch.object(i,name,value);ctx.start();self.addCleanup(ctx.stop)
        ctx=patch.object(i.signal,"signal");ctx.start();self.addCleanup(ctx.stop)
    def test_happy(self):
        i.apply(self.new,self.bak)
        i.verify(self.old,i.AFTER);i.verify(self.bak,i.BEFORE)
        self.assertIn("APPLIED",(self.bak/"install.jsonl").read_text())
        self.assertTrue(all(set(x.args[2:])=={i.SOCK,i.MCP} for x in self.run.call_args_list))
    def test_ready_failure(self):
        i.ready.side_effect=[RuntimeError("fixture"),None]
        with self.assertRaises(RuntimeError):i.apply(self.new,self.bak)
        i.verify(self.old,i.BEFORE)
        self.assertFalse((self.old/"maintenance_v2.py").exists())
        self.assertIn("ROLLED_BACK",(self.bak/"install.jsonl").read_text())
    def test_partial_swap(self):
        replace=i.replace
        def fail_once(src,dst):
            if src==self.new/"adapter_update.py":raise InterruptedError()
            replace(src,dst)
        with patch.object(i,"replace",side_effect=fail_once),self.assertRaises(InterruptedError):i.apply(self.new,self.bak)
        i.verify(self.old,i.BEFORE)
        self.assertEqual(set(x.name for x in self.old.iterdir()),set(i.BEFORE))
    def test_queue_guard(self):
        with patch.object(i,"STATE",self.d),patch.object(i,"run",return_value="inactive"):
            (self.d/"pending.json").write_text('{"expires":9999999999}')
            with self.assertRaises(RuntimeError):idle_real()
    def test_refuse_ci(self):
        with patch.object(i,"get",return_value=json.dumps({"id":-1})),self.assertRaises(RuntimeError):i.ci()
    def test_tampered_payload(self):
        with patch.object(i,"get",return_value=b"wrong"),self.assertRaises(RuntimeError):i.stage(self.new)
    def test_ci_pinned_workflow(self):
        r=dict(id=i.RUN_ID,head_sha=i.REV,head_branch="infra/mcp-maintenance-v2",
               head_repository={"full_name":i.REPO},event="push",status="completed",
               conclusion="success",path=i.WORKFLOW)
        jobs=dict(total_count=1,jobs=[dict(name="regression",conclusion="success")])
        with patch.object(i,"WORKFLOW_SHA",i.sha(b"workflow")),patch.object(i,"get",side_effect=[json.dumps(r),b"workflow",json.dumps(jobs)]):
            i.ci()
        with patch.object(i,"get",side_effect=[json.dumps(r),b"wrong"]),self.assertRaisesRegex(RuntimeError,"CI workflow mismatch"):
            i.ci()
    def test_stage_runs_unprivileged(self):
        payload={n:(self.new/n).read_bytes() for n in i.AFTER}
        def download(url):
            self.assertIn("/"+i.REV+"/deploy/auth0-mcp/",url)
            return payload[url.rsplit("/",1)[1]]
        with patch.object(i,"get",side_effect=download),patch.object(i.subprocess,"run") as test_run:
            i.stage(self.new)
        argv=test_run.call_args.args[0]
        self.assertEqual(argv[:7],["/usr/sbin/runuser","-u","avc-auth0-mcp","--","/usr/bin/env","-i","PATH=/usr/bin:/bin"])
        self.assertIn("test_adapter_update",argv)
        self.assertEqual(test_run.call_args.kwargs["cwd"],self.new)
        self.assertTrue(test_run.call_args.kwargs["check"])
        self.assertEqual(self.new.stat().st_mode&0o777,0o755)
        for n in i.AFTER:self.assertEqual((self.new/n).stat().st_mode&0o777,0o644)
    def test_manifest(self):
        self.assertRegex(i.REV,r"^[0-9a-f]{40}$")
        self.assertGreater(i.RUN_ID,0)
        self.assertTrue(set(i.CHANGES)<=after_real.keys())
        self.assertTrue(set(i.CHANGES)-{"maintenance_v2.py"}<=i.BEFORE.keys())
        for n,h in after_real.items():
            self.assertEqual(Path(n).name,n)
            self.assertRegex(h,r"^[0-9a-f]{64}$")
        # The CI verifies every digest against immutable git objects, not the
        # mutable checkout, which can contain a later adapter candidate.
if __name__=="__main__":unittest.main()
