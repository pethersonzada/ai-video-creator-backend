"""Trusted Atelier adapter for the isolated worker, not the Oracle control plane.

The worker operator supplies reviewed local frontend checkout, preinstalled models and
executables. Never use a URL or command from a storyboard. The Ledger independently
validates the MP4/SRT before publishing a result.
"""
import json
import logging
import re
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

from cinema_direction import DirectionBoard
from render_worker import RenderError, RenderAudioError, AUDIO_ERROR_CODES, MAX_FRAMES, MAX_BYTES


log = logging.getLogger('avc.render')


# Strict allowlist: never relay arbitrary child output, filenames or error messages.
METRIC = re.compile(r"AVC_RENDER (?:voice_start|voice_done|audio_preflight_done|render_start|render_done|verify_done|encoder_done|mux_done) elapsed_ms=[0-9]{1,10}|AVC_RENDER frames_start total=[0-9]{1,4}|AVC_RENDER frames_progress done=[0-9]{1,4} total=[0-9]{1,4} elapsed_ms=[0-9]{1,10} drain_ms=[0-9]{1,10}|AVC_RENDER metrics pose_ms=[0-9]{1,10} submit_ms=[0-9]{1,10} readback_ms=[0-9]{1,10} transfer_ms=[0-9]{1,10} drain_ms=[0-9]{1,10}")

AUDIO_DIAGNOSTIC = re.compile(r"AVC_AUDIO_(ERROR|RETRY) code=([a-z_]{1,40}) kind=(ValueError|TypeError|IndexError|KeyError|RuntimeError|OSError|TimeoutExpired|CalledProcessError|FloatingPointError|OverflowError|InvalidArgument|Fail|RuntimeException|AssertionError|AudioFailure|Unknown) shot=(-1|[0-9]{1,3}) attempt=([0-3])")

class AtelierRenderer:
    @staticmethod
    def _metrics(stream, phase=None, audio_errors=None):
        while True:
            pos = stream.tell()
            line = stream.readline(4096)
            if not line:
                return
            if not line.endswith(b"\n"):
                if len(line) < 4096:
                    stream.seek(pos)
                    return
                # A long line cannot be a valid metric. Discard its remainder.
                while line and not line.endswith(b"\n"):
                    line = stream.readline(4096)
                continue
            text = line.decode("ascii", errors="replace").strip()
            diagnostic=AUDIO_DIAGNOSTIC.fullmatch(text)
            if diagnostic and diagnostic[2] in AUDIO_ERROR_CODES and -1<=int(diagnostic[4])<=127:
                log.warning("%s",text)
                if audio_errors is not None and diagnostic[1]=="ERROR":audio_errors.append(diagnostic[2])
                continue
            if METRIC.fullmatch(text):
                log.warning("%s", text)
                if phase is not None:
                    name=text.split()[1]
                    if name=="voice_start":
                        phase("voice")
                    elif name in ("voice_done","render_start"):
                        phase("render_preparation")
                    elif name=="frames_start":
                        phase("rendering",0,int(text.split("total=")[1]))
                    elif name=="frames_progress":
                        values=dict(item.split("=") for item in text.split()[2:])
                        done,total=int(values["done"]),int(values["total"])
                        phase("encoding" if done==total else "rendering",done,total)
                    elif name in ("mux_done","render_done"):
                        phase("validation")

    @staticmethod
    def _resources(pid):
        # Process-group RSS is a sum, not proportional set size; CPU is a ps lifetime average.
        try:
            report = subprocess.run(["ps","-eo","pgid=,rss=,pcpu="], capture_output=True,
                                    text=True, check=True, timeout=3)
            rows = [line.split() for line in report.stdout.splitlines()]
            group = [(int(r[1]),float(r[2])) for r in rows if len(r)==3 and r[0]==str(pid)]
            log.warning("atelier phase=resources processes=%d rss_kib_sum=%d cpu_pct_sum=%.1f",
                        len(group),sum(r[0] for r in group),sum(r[1] for r in group))
        except (OSError, ValueError, subprocess.SubprocessError):
            log.warning("atelier phase=resources unavailable")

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
        return self.render_with_phases(board,profile,output,progress,cancelled,None)

    def render_with_phases(self, board, profile, output, progress, cancelled, phase):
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
            metrics_path = Path(temp) / 'metrics.log'
            metrics_out = metrics_path.open('wb')
            metrics_in = metrics_path.open('rb')
            try:
                process = subprocess.Popen(
                [str(self.node), str(self.entry), str(path), str(output), str(self.assets), profile],
                cwd=self.web, env=env, stdin=subprocess.DEVNULL,
                    stdout=metrics_out, stderr=subprocess.DEVNULL, start_new_session=True,
                )
            except BaseException:
                metrics_out.close()
                metrics_in.close()
                raise
            try:
                audio_errors=[]
                next_report = started + 15
                while process.poll() is None:
                    self._metrics(metrics_in, phase, audio_errors)
                    now = time.monotonic()
                    if now >= next_report:
                        log.warning('atelier phase=process_active elapsed_s=%.1f', now-started)
                        self._resources(process.pid)
                        next_report = now + 15
                    if cancelled() or time.monotonic() >= deadline:
                        raise RenderError("cancelled_or_expired")
                    time.sleep(.25)
                self._metrics(metrics_in, phase, audio_errors)
                log.warning('atelier phase=process_exit elapsed_s=%.1f exit_code=%s', time.monotonic()-started, process.returncode)
                if process.returncode != 0:
                    if audio_errors:raise RenderAudioError(audio_errors[-1])
                    raise RenderError("atelier_stage_failed")
                if cancelled():
                    raise RenderError("cancelled_or_expired")
                if output.is_symlink() or not output.is_file() or not 0 < output.stat().st_size <= MAX_BYTES:
                    raise RenderError("output_limit")
                # Only count fully encoded frames. Ledger verifies the same output independently.
                if phase is not None:
                    phase('validation')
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
                try:
                    self._stop(process)
                finally:
                    metrics_out.close()
                    metrics_in.close()
