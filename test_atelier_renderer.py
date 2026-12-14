"""Process boundary tests; no provider, model download or production host."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from atelier_renderer import AtelierRenderer
from render_worker import RenderError
from test_cinema_direction import sample


class AtelierRendererTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "web/atelier").mkdir(parents=True)
        (self.root / "web/atelier/render-production.mjs").touch()
        (self.root / "assets").mkdir()
        self.renderer = AtelierRenderer(self.root, self.root / "assets", sys.executable, sys.executable)
        self.out = self.root / "result.mp4"

    def test_virtualenv_launcher_path_is_preserved(self):
        launcher = self.root / "venv/bin/python"
        launcher.parent.mkdir(parents=True)
        launcher.symlink_to(sys.executable)
        renderer = AtelierRenderer(self.root, self.root / "assets", launcher, sys.executable)
        self.assertEqual(renderer.python, launcher.absolute())
        self.assertNotEqual(renderer.python, launcher.resolve())

    def test_cancelled_does_not_start_process(self):
        with patch("atelier_renderer.subprocess.Popen") as spawn:
            with self.assertRaisesRegex(RenderError, "cancelled_or_expired"):
                self.renderer.render(sample(), "cinema-720", self.out, Mock(), lambda: True)
            spawn.assert_not_called()

    def test_invalid_board_never_runs(self):
        board = sample()
        board["command"] = "arbitrary"
        with patch("atelier_renderer.subprocess.Popen") as spawn:
            with self.assertRaises(ValueError):
                self.renderer.render(board, "cinema-720", self.out, Mock(), lambda: False)
            spawn.assert_not_called()

    def test_existing_result_is_not_overwritten(self):
        self.out.write_bytes(b"existing")
        with patch("atelier_renderer.subprocess.Popen") as spawn:
            with self.assertRaisesRegex(RenderError, "output_exists"):
                self.renderer.render(sample(), "cinema-720", self.out, Mock(), lambda: False)
            spawn.assert_not_called()
        self.assertEqual(self.out.read_bytes(), b"existing")

    def test_worker_does_not_inherit_credentials(self):
        child = Mock()
        child.poll.return_value = 1
        child.returncode = 1
        child.pid = 12345
        with patch.dict(os.environ, {"BYOK_MASTER_KEY": "fixture-secret", "DATABASE_URL": "fixture-db"}):
            with patch("atelier_renderer.subprocess.Popen", return_value=child) as spawn, patch("atelier_renderer.os.killpg"):
                with self.assertRaisesRegex(RenderError, "atelier_stage_failed"):
                    self.renderer.render(sample(), "cinema-720", self.out, Mock(), lambda: False)
        env = spawn.call_args.kwargs["env"]
        self.assertNotIn("BYOK_MASTER_KEY", env)
        self.assertNotIn("DATABASE_URL", env)
        self.assertFalse(self.out.exists())
