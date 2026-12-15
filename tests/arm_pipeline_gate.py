"""One native ARM64 end-to-end compatibility test, not a performance benchmark.
Uses only a synthetic research fixture, actual FP32+Chromium+FFmpeg+Ledger.
"""
import os,sys,json,hashlib,time,shutil
from pathlib import Path
assert os.environ.get("GITHUB_ACTIONS")=="true"
assert os.uname().machine=="aarch64"
sys.path.insert(0,os.environ["AVC_BACKEND_CHECKOUT"])
from cinema_direction import DirectionBoard
from render_worker import Ledger
from atelier_renderer import AtelierRenderer
from test_cinema_direction import sample
out=Path(sys.argv[1]);out.mkdir(exist_ok=True)
board=DirectionBoard.model_validate(sample()).model_dump(exclude_none=True)
ledger=Ledger(out/"ledger")
job=ledger.submit("arm-compatibility",board,"cinema-720")
adapter=AtelierRenderer(os.environ["AVC_TEST_RENDER_CHECKOUT"],os.environ["AVC_TEST_RENDER_ASSETS"],os.environ["AVC_TEST_RENDER_PYTHON"],os.environ["AVC_TEST_RENDER_NODE"])
started=time.monotonic()
state=ledger.run_one(adapter)
result=ledger.get("arm-compatibility",job["id"])
report={"architecture":os.uname().machine,"state":state,"elapsed_seconds":time.monotonic()-started,"ledger":result,"fixture":"synthetic ARM compatibility; not production or SLO evidence"}
(out/"result.json").write_text(json.dumps(report,indent=2))
assert state=="completed"
assert result["frames"]==result["total"] and result["frames"]>0
for kind in ("mp4","srt"):
    with ledger.open_result("arm-compatibility",job["id"],kind) as src,(out/("verified."+kind)).open("wb") as dst:shutil.copyfileobj(src,dst)
assert hashlib.file_digest((out/"verified.mp4").open("rb"),"sha256").hexdigest()==result["digest"]
