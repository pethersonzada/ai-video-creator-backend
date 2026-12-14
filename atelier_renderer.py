"""Trusted Atelier adapter for the isolated worker, not the Oracle control plane.

The worker operator supplies reviewed local frontend checkout, preinstalled models and
executables. Never use a URL or command from a storyboard. The Ledger independently
validates the MP4/SRT before publishing a result.
"""
import json
import logging
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

from cinema_direction import DirectionBoard
from render_worker import RenderError, MAX_FRAMES, MAX_BYTES


log = logging.getLogger('avc.render')


class AtelierRenderer:
    def __init__(self, checkout, assets, python, node="/usr/bin/node", timeout=1650):
        self.web = Path(checkout).resolve(strict=True) / "web"
        self.entry = (self.web / "atelier/render-production.mjs").resolve(strict=True)
        self.assets = Path(assets).resolve(strict=True)
        # Python's venv launcher must keep its original path: resolving its symlink
        # bypasses pyvenv.cfg and silently selects the system interpreter.
        self.python = Path(python).absolute()
        self.node = Path(node).absolute()
        if not self.python.is_file() or not self.node.is_file():
            raise RenderError("atelier_executable_unavailable")
        if not self.entry.is_file() or not self.assets.is_dir():
            raise RenderError("atelier_assets_unavailable")
        if not 1 <= timeout <= 1650:
            raise RenderError("render_timeout_limit")
        self.timeout = timeout

    @staticmethod
    def _stop(process):
        # Stop the entire subprocess group, including Python/Chromium/FFmpeg children.
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        # The leader may already have exited while a child is still alive.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)

    def render(self, board, profile, output, progress, cancelled):
        if profile not in ("economy-720", "cinema-720", "cinema-1080"):
            raise RenderError("profile")
        if cancelled():
            raise RenderError("cancelled_or_expired")
        valid = DirectionBoard.model_validate(board)
        raw = valid.model_dump_json(exclude_none=True).encode("utf-8")
        if len(raw) > 96_000:
            raise RenderError("board_size")
        output = Path(output).resolve()
        if output.exists() or output.with_suffix(".srt").exists():
            raise RenderError("output_exists")
        deadline = time.monotonic() + self.timeout
        with tempfile.TemporaryDirectory(prefix=".atelier-input-", dir=output.parent) as temp:
            path = Path(temp) / "board.json"
            path.write_bytes(raw)
            path.chmod(0o600)
            # Do not give the renderer database URLs, provider keys or signing credentials.
            env = {k: os.environ[k] for k in (
                "PATH", "HOME", "LANG", "LC_ALL", "PLAYWRIGHT_BROWSERS_PATH"
            ) if k in os.environ}
            env["AVC_ATELIER_PYTHON"] = str(self.python)
            started = time.monotonic()
            log.warning('atelier phase=process_start profile=%s', profile)
            process = subprocess.Popen(
                [str(self.node), str(self.entry), str(path), str(output), str(self.assets), profile],
                cwd=self.web, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
            )
            try:
                next_report = started + 15
                while process.poll() is None:
                    now = time.monotonic()
                    if now >= next_report:
                        log.warning('atelier phase=process_active elapsed_s=%.1f', now-started)
                        next_report = now + 15
                    if cancelled() or time.monotonic() >= deadline:
                        raise RenderError("cancelled_or_expired")
                    time.sleep(.25)
                log.warning('atelier phase=process_exit elapsed_s=%.1f exit_code=%s', time.monotonic()-started, process.returncode)
                if process.returncode != 0:
                    raise RenderError("atelier_stage_failed")
                if cancelled():
                    raise RenderError("cancelled_or_expired")
                if output.is_symlink() or not output.is_file() or not 0 < output.stat().st_size <= MAX_BYTES:
                    raise RenderError("output_limit")
                # Only count fully encoded frames. Ledger verifies the same output independently.
                probe_start = time.monotonic()
                log.warning('atelier phase=probe_start')
                report = subprocess.run(
                    ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                     "-show_entries", "stream=nb_read_frames", "-of", "json", str(output)],
                    capture_output=True, check=True, timeout=60, env=env,
                )
                total = int(json.loads(report.stdout)["streams"][0]["nb_read_frames"])
                if not 0 < total <= MAX_FRAMES:
                    raise RenderError("frame_limit")
                log.warning('atelier phase=probe_complete elapsed_s=%.1f frames=%d', time.monotonic()-probe_start, total)
                progress(total, total)
                return {"frames": total, "engine": "atelier-kokoro"}
            except BaseException:
                output.unlink(missing_ok=True)
                output.with_suffix(".srt").unlink(missing_ok=True)
                raise
            finally:
                self._stop(process)
