"""Run only on an explicitly approved host, never automatically on API startup."""
import argparse
import fcntl
from pathlib import Path
import threading
import time
from atelier_renderer import AtelierRenderer
from render_worker import Ledger

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--checkout", required=True)
    parser.add_argument("--assets", required=True)
    parser.add_argument("--python", required=True)
    parser.add_argument("--node", default="/usr/bin/node")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_mode & 0o077:
        raise RuntimeError("Render directory must be private")
    adapter = AtelierRenderer(args.checkout, args.assets, args.python, args.node)
    store = Ledger(root)
    marker = root / "worker.ready"
    with (root / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        store.recover()
        stop = threading.Event()
        def heartbeat():
            while not stop.is_set():
                marker.touch(mode=0o600)
                stop.wait(5)
        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        try:
            while True:
                if store.run_one(adapter) is None:
                    time.sleep(1)
        finally:
            stop.set()
            thread.join()
            marker.unlink(missing_ok=True)

if __name__ == "__main__":
    main()
