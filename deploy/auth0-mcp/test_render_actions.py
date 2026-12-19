import ast
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from render_action_body import perform

class RenderActionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.root.chmod(0o700)
        (self.root/"worker.ready").touch()
        self.account="b5d12956-1f2e-4970-a968-dcf2fb153172"
        self.job="e4d12956-1f2e-4970-a968-dcf2fb153173"
        self.ledger=Mock()
        self.db=Mock()
        self.context=Mock()
        self.context.__enter__=Mock(return_value=self.db)
        self.context.__exit__=Mock(return_value=False)
        self.board=Mock()
        self.params={"job_id":self.job,"profile":"economy-720"}
    def invoke(self,role,params):
        perform(role,params,self.account,self.root,lambda:self.context,lambda root:self.ledger,self.board)
    def test_tested_body_matches_all_payloads(self):
        root=Path(__file__).resolve().parent
        for role in ('job_generate','job_cancel','job_resume'):
            tree=ast.parse((root/(role+'.payload')).read_text())
            child=[ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='CHILD' for t in n.targets)]
            self.assertEqual(child,[(root/'render_action_body.py').read_text()])
    def test_tenant_predicate_and_deduplication(self):
        self.db.execute.return_value.fetchone.return_value=({"operation":"scene","production":{"fixture":1}},"succeeded")
        self.ledger.for_source.return_value=None
        self.invoke("job_generate",self.params)
        self.db.execute.assert_any_call("SELECT set_config('app.account_id',%s,true)",(self.account,))
        self.db.execute.assert_any_call("SELECT result,status FROM video_jobs WHERE account_id=%s AND id=%s",(self.account,self.job))
        self.ledger.submit.assert_called_once()
        self.ledger.for_source.return_value={"id":"already exists"}
        self.invoke("job_generate",self.params)
        self.ledger.submit.assert_called_once()
    def test_missing_owner_denied(self):
        self.db.execute.return_value.fetchone.return_value=None
        with self.assertRaises(RuntimeError):self.invoke("job_generate",self.params)
        self.ledger.submit.assert_not_called()
    def test_cancel_and_resume_tenant(self):
        self.invoke("job_cancel",{"job_id":self.job})
        self.ledger.cancel.assert_called_once_with(self.account,self.job)
        self.ledger.get.return_value=None
        with self.assertRaises(RuntimeError):self.invoke("job_resume",{"job_id":self.job})
        self.ledger.retry.assert_not_called()
        self.ledger.get.return_value={"id":self.job}
        self.invoke("job_resume",{"job_id":self.job})
        self.ledger.retry.assert_called_once_with(self.account,self.job)
    def test_offline_does_not_submit(self):
        (self.root/"worker.ready").unlink()
        with self.assertRaises(RuntimeError):self.invoke("job_generate",self.params)
        self.ledger.submit.assert_not_called()
if __name__=="__main__":unittest.main()
