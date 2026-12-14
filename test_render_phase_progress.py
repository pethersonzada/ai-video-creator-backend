import io
import tempfile
import unittest
from atelier_renderer import AtelierRenderer
from render_worker import Ledger, RenderError
from test_render_worker import Adapter
from test_cinema_direction import sample

class PhaseProgress(unittest.TestCase):
    def test_persisted_phases_not_encoded_or_validated(self):
        with tempfile.TemporaryDirectory() as root:
            now=[1000]
            ledger=Ledger(root,lambda:now[0])
            ident=ledger.submit("alice",sample(),"cinema-720")["id"]
            job=ledger.claim()
            self.assertEqual(ledger.get("alice",ident)["phase"],"preparing")
            for phase in ("voice","render_preparation"):
                ledger.report_phase(ident,1,phase)
            ledger.report_phase(ident,1,"rendering",30,90)
            now[0]+=17
            value=Ledger(root,lambda:now[0]).get("alice",ident)
            self.assertEqual((value["processedFrames"],value["plannedFrames"],value["frames"],value["validatedFrames"],value["elapsedSeconds"]),(30,90,0,0,17))
            self.assertIsNone(ledger.get("bob",ident))
            for phase,p,t in (("rendering",29,90),("rendering",31,91),("voice",None,None),("rendering",100,90)):
                with self.assertRaises(RenderError):ledger.report_phase(ident,1,phase,p,t)
            ledger.report_phase(ident,1,"encoding",90,90)
            ledger.progress(ident,1,90,90)
            ledger.report_phase(ident,1,"validation")
            self.assertEqual(ledger.get("alice",ident)["validatedFrames"],0)
            ledger.cancel("alice",ident)
            with self.assertRaises(RenderError):ledger.report_phase(ident,1,"validation")
            ledger.recover()
            frozen=ledger.get("alice",ident)["elapsedSeconds"]
            now[0]+=100
            self.assertEqual(ledger.get("alice",ident)["elapsedSeconds"],frozen)

    def test_parser_emits_real_milestones(self):
        events=[]
        raw=io.BytesIO(b'AVC_RENDER voice_start elapsed_ms=0\nAVC_RENDER voice_done elapsed_ms=99\nAVC_RENDER render_start elapsed_ms=0\nAVC_RENDER frames_start total=60\nAVC_RENDER frames_progress done=30 total=60 elapsed_ms=1234 drain_ms=1\nAVC_RENDER frames_progress done=60 total=60 elapsed_ms=2345 drain_ms=2\nAVC_RENDER render_done elapsed_ms=3000\n')
        AtelierRenderer._metrics(raw,lambda *event:events.append(event))
        self.assertEqual(events,[("voice",),("render_preparation",),("render_preparation",),("rendering",0,60),("rendering",30,60),("encoding",60,60),("validation",)])

    def test_legacy_adapter_validation_and_retry_reset(self):
        with tempfile.TemporaryDirectory() as root:
            ledger=Ledger(root)
            ident=ledger.submit("alice",sample(),"economy-720")["id"]
            self.assertEqual(ledger.run_one(Adapter()),"completed")
            value=ledger.get("alice",ident)
            self.assertEqual(value["validatedFrames"],value["frames"])
            self.assertGreater(value["validatedFrames"],0)
            self.assertEqual(value["phase"],"validation")
            other=ledger.submit("alice",sample(),"economy-720")["id"]
            ledger.claim()
            ledger.report_phase(other,1,"rendering",2,6)
            ledger.recover()
            ledger.retry("alice",other)
            value=ledger.get("alice",other)
            self.assertEqual((value["phase"],value["processedFrames"],value["plannedFrames"],value["elapsedSeconds"]),(None,0,0,None))
            ledger.claim()
            with self.assertRaises(RenderError):ledger.report_phase(other,1,"rendering",3,6)
