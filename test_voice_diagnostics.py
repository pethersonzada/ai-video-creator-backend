import io
import unittest
import tempfile
from pathlib import Path
from atelier_renderer import AtelierRenderer
from render_worker import Ledger,RenderAudioError
from test_cinema_direction import sample

class VoiceDiagnostics(unittest.TestCase):
    def test_allowlist(self):
        errors=[]
        stream=io.BytesIO(b"AVC_AUDIO_RETRY code=voice_alignment kind=ValueError shot=2 attempt=1\nAVC_AUDIO_ERROR code=voice_inference kind=Fail shot=2 attempt=3\nAVC_AUDIO_ERROR code=secret kind=ValueError shot=2 attempt=3\nAVC_AUDIO_ERROR code=voice_setup kind=private shot=2 attempt=3\n")
        with self.assertLogs("avc.render",level="WARNING") as logs:
            AtelierRenderer._metrics(stream,audio_errors=errors)
        self.assertEqual(errors,["voice_inference"])
        self.assertEqual(len(logs.output),2)
    def test_ledger_retains_code_and_no_output(self):
        class Adapter:
            def render(self,board,profile,output,progress,cancelled):
                output.write_bytes(b"not media")
                raise RenderAudioError("voice_alignment")
        with tempfile.TemporaryDirectory() as root:
            ledger=Ledger(root)
            task=ledger.submit("synthetic",sample(),"cinema-720")
            self.assertEqual(ledger.run_one(Adapter()),"failed")
            state=ledger.get("synthetic",task["id"])
            self.assertEqual(state["error"],"voice_alignment")
            self.assertEqual(state["validatedFrames"],0)
            self.assertFalse(ledger.path(task["id"],1).exists())
            self.assertIsNone(state["digest"])
