import io
import unittest
from atelier_renderer import AtelierRenderer

class RenderObservability(unittest.TestCase):
    def test_allowlisted_metrics_only(self):
        data = io.BytesIO(b'ignored\nAVC_RENDER voice_done elapsed_ms=120\nAVC_RENDER voice_done elapsed_ms=120 extra=invalid\nAVC_RENDER frames_progress done=30 total=900 elapsed_ms=9000 drain_ms=100\n')
        with self.assertLogs('avc.render', level='WARNING') as logs:
            AtelierRenderer._metrics(data)
        self.assertEqual(len(logs.output), 2)
        self.assertIn('voice_done elapsed_ms=120', logs.output[0])
        self.assertIn('frames_progress done=30', logs.output[1])

    def test_incomplete_line(self):
        data = io.BytesIO(b'AVC_RENDER voice_done elapsed_ms=12')
        AtelierRenderer._metrics(data)
        self.assertEqual(data.tell(), 0)
        data.seek(0, 2)
        data.write(b'0\n')
        data.seek(0)
        with self.assertLogs('avc.render', level='WARNING') as logs:
            AtelierRenderer._metrics(data)
        self.assertIn('elapsed_ms=120', logs.output[0])
