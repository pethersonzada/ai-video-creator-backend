"""Render API ownership and retry contract; no provider network or production host."""
import os
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from render_api import make_router
from render_worker import Ledger
from test_cinema_direction import sample
from test_render_worker import Adapter

class RenderApiTest(unittest.TestCase):
    def test_owner_submission_recovery_and_download(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"AVC_RENDER_ROOT": root}):
            job = uuid.uuid4()
            revised = uuid.uuid4()
            def account(authorization: str = Header(default="")):
                if authorization not in ("alice","bob"):
                    raise HTTPException(401)
                return {"id": authorization}
            def get_job(uid, ident):
                if uid == "alice" and ident in (job,revised):
                    return {"status":"succeeded","result":{"operation":"scene" if ident==revised else "episode","production":sample()}}
            app = FastAPI()
            app.include_router(make_router(account,get_job))
            with TestClient(app) as client:
                h = {"Authorization":"alice"}
                other = {"Authorization":"bob"}
                url = f"/api/jobs/{job}/render"
                self.assertEqual(client.post(url,json={}).status_code,401)
                self.assertEqual(client.post(url,headers=other,json={}).status_code,404)
                self.assertEqual(client.post(url,headers=h,json={}).status_code,503)
                Path(root,"worker.ready").touch()
                first = client.post(url,headers=h,json={})
                self.assertEqual(first.status_code,202,first.text)
                ident = first.json()["id"]
                self.assertEqual(client.post(url,headers=h,json={}).json()["id"],ident)
                self.assertEqual(client.get(url,headers=h).json()["task"]["id"],ident)
                queued=client.get(url,headers=h).json()["task"]
                self.assertIsNone(queued["phase"])
                self.assertEqual(queued["validatedFrames"],0)
                self.assertEqual(queued["processedFrames"],0)
                self.assertIsNone(queued["elapsedSeconds"])
                base = f"/api/renders/{ident}"
                self.assertEqual(client.get(base,headers=other).status_code,404)
                self.assertEqual(client.post(base+"/cancel",headers=other,json={}).status_code,404)
                self.assertEqual(client.get(base+"/media",headers=h).status_code,404)
                self.assertEqual(Ledger(root).run_one(Adapter()),"completed")
                result = client.get(base,headers=h).json()
                self.assertEqual(result["state"],"completed")
                self.assertEqual(result["phase"],"validation")
                self.assertEqual(result["validatedFrames"],result["frames"])
                self.assertGreater(result["validatedFrames"],0)
                self.assertEqual(client.get(base+"/media",headers=other).status_code,404)
                response = client.get(base+"/media",headers=h)
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.headers["content-type"],"video/mp4")
                self.assertIn(b"ftyp",response.content[:64])
                self.assertEqual(len(response.content),result["bytes"])
                scene_url=f"/api/jobs/{revised}/render"
                self.assertEqual(client.post(scene_url,headers=other,json={}).status_code,404)
                self.assertEqual(client.post(scene_url,headers=h,json={}).status_code,202)
