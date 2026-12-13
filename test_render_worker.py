import tempfile
import unittest
from pathlib import Path
from render_worker import Ledger, RenderError
from test_cinema_direction import sample

class Adapter:
    def render(self,board,profile,output,progress,cancelled):
        assert board["version"]==2
        progress(1,3)
        progress(3,3)
        output.write_bytes(b"fixture-only-not-a-video")
    def validate(self,output,profile):
        # Deliberate fixture: production adapter must decode real MP4.
        return dict(codec="h264",audio="aac",fps=30,width=720,height=1280,decoded=True)

class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.now=1000
        self.ledger=Ledger(self.dir.name,lambda:self.now)
    def submit(self,account="alice"):
        return self.ledger.submit(account,sample(),"economy-720")["id"]
    def test_persistence_and_scoped_result(self):
        ident=self.submit()
        second=Ledger(self.dir.name,lambda:self.now)
        self.assertEqual(second.run_one(Adapter()),"completed")
        self.assertEqual(self.ledger.get("alice",ident)["frames"],3)
        self.assertIsNone(second.get("bob",ident))
        with self.assertRaises(RenderError):second.open_result("bob",ident)
        with second.open_result("alice",ident) as stream:
            self.assertEqual(stream.read(),b"fixture-only-not-a-video")
        second.path(ident,1).write_bytes(b"x")
        with self.assertRaises(RenderError):second.open_result("alice",ident)
    def test_cancel_and_recovery(self):
        ident=self.submit()
        job=self.ledger.claim()
        self.assertIsNone(self.ledger.claim())
        self.ledger.progress(ident,job["attempts"],1,3)
        self.ledger.cancel("bob",ident)
        self.assertFalse(self.ledger.cancelled(ident,1))
        self.ledger.cancel("alice",ident)
        self.assertTrue(self.ledger.cancelled(ident,1))
        self.ledger.recover()
        self.assertEqual(self.ledger.get("alice",ident)["state"],"cancelled")
        other=self.submit()
        self.ledger.claim()
        self.ledger.recover()
        self.assertEqual(self.ledger.get("alice",other)["state"],"interrupted")
        self.ledger.retry("alice",other)
        self.assertEqual(self.ledger.run_one(Adapter()),"completed")
        self.assertEqual(self.ledger.get("alice",other)["attempts"],2)
    def test_limits_and_validation(self):
        board=sample()
        board["command"]="echo arbitrary"
        with self.assertRaises(ValueError):self.ledger.submit("alice",board,"economy-720")
        ident=self.submit()
        self.submit()
        with self.assertRaises(RenderError):self.submit()
        job=self.ledger.claim()
        with self.assertRaises(RenderError):self.ledger.progress(job["id"],1,1,2701)
        self.ledger.progress(job["id"],1,2,3)
        with self.assertRaises(RenderError):self.ledger.progress(job["id"],1,1,3)
        self.now+=1801
        self.assertTrue(self.ledger.cancelled(job["id"],1))
    def test_bad_output_never_downloadable(self):
        class Bad(Adapter):
            def validate(self,output,profile):
                return dict(codec="vp9",decoded=True)
        ident=self.submit()
        self.assertEqual(self.ledger.run_one(Bad()),"failed")
        with self.assertRaises(RenderError):self.ledger.open_result("alice",ident)
        self.assertFalse(self.ledger.path(ident,1).exists())

if __name__=="__main__":
    unittest.main()
