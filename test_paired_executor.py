import hashlib,secrets,tempfile,threading,time,unittest
from pathlib import Path
from fastapi import FastAPI
from fastapi.testclient import TestClient
from paired_executor import PairedRenderer
from render_worker import Ledger,RenderError
from test_render_worker import Adapter
from test_cinema_direction import sample

class PairedTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.store=Ledger(self.root)
        self.token=secrets.token_urlsafe(32);self.agent=secrets.token_hex(16)
        self.broker=PairedRenderer(self.token,lease_seconds=5)
        app=FastAPI();app.include_router(self.broker.router())
        self.client=TestClient(app);self.addCleanup(self.client.close)
        self.headers={"Authorization":"Bearer "+self.token,"X-Agent":self.agent}
    def request(self,method,route,**kw):
        return self.client.request(method,"/experimental/executor/v1"+route,**kw)
    def start(self):
        bob=self.store.submit("bob",sample(),"cinema-720")["id"]
        alice=self.store.submit("alice",sample(),"cinema-720")["id"]
        self.result=[]
        t=threading.Thread(target=lambda:self.result.append(self.store.run_one(self.broker,account="alice")),daemon=True);t.start()
        task=None
        for _ in range(100):
            task=self.request("POST","/claim",headers=self.headers).json()["task"]
            if task:break
            time.sleep(.02)
        self.assertIsNotNone(task)
        self.assertEqual(self.store.get("bob",bob)["state"],"queued")
        self.headers["X-Lease"]=task["lease"]
        return alice,bob,t
    def test_presence_requires_authenticated_contact(self):
        self.assertFalse(self.broker.connected())
        self.assertEqual(self.request("POST","/claim",headers={"X-Agent":self.agent}).status_code,401)
        self.assertFalse(self.broker.connected())
        self.assertIsNone(self.request("POST","/claim",headers=self.headers).json()["task"])
        self.assertTrue(self.broker.connected())
        with self.broker.lock:
            self.broker.last_seen-=self.broker.ttl+1
        self.assertFalse(self.broker.connected())
    def test_remote_account_capability_scope(self):
        from unittest.mock import patch
        from render_api import online
        (self.root/"worker.ready").touch()
        with patch.dict("os.environ",{"AVC_REMOTE_ACCOUNT":"alice"}):
            self.assertTrue(online(self.store,"alice"))
            self.assertFalse(online(self.store,"bob"))
            self.assertFalse(online(self.store))
    def test_authenticated_scoped_result_and_digest(self):
        self.assertEqual(self.request("POST","/claim",headers={"X-Agent":self.agent}).status_code,401)
        alice,bob,t=self.start()
        self.assertIsNone(self.request("POST","/claim",headers={**self.headers,"X-Agent":secrets.token_hex(16)}).json()["task"])
        self.assertEqual(self.request("POST","/heartbeat",headers={**self.headers,"X-Lease":"wrong"}).status_code,409)
        self.assertEqual(self.request("POST","/finish",headers=self.headers).status_code,409)
        self.assertEqual(self.request("POST","/progress",headers=self.headers,json={"phase":"rendering","processed":1,"planned":6}).status_code,200)
        self.assertEqual(self.store.get("alice",alice)["processedFrames"],1)
        self.assertEqual(self.request("POST","/progress",headers=self.headers,json={"phase":"rendering","processed":0,"planned":6}).status_code,409)
        with tempfile.TemporaryDirectory() as d:
            fixture=Path(d)/"fixture.mp4"
            Adapter().render(sample(),"cinema-720",fixture,lambda f,n:None,lambda:False)
            for kind,p in (("mp4",fixture),("srt",fixture.with_suffix(".srt"))):
                raw=p.read_bytes()
                self.assertEqual(self.request("PUT","/result/"+kind,headers={**self.headers,"X-Sha256":"0"*64},content=raw).status_code,422)
                self.assertEqual(self.request("PUT","/result/"+kind,headers={**self.headers,"X-Sha256":hashlib.sha256(raw).hexdigest()},content=raw).status_code,200)
            self.assertEqual(self.request("POST","/progress",headers=self.headers,json={"encoded":6,"total":6}).status_code,200)
            self.assertEqual(self.request("POST","/finish",headers=self.headers).status_code,200)
            t.join(30);self.assertEqual(self.result,["completed"])
            with self.store.open_result("alice",alice) as stream:self.assertEqual(stream.read(),fixture.read_bytes())
            with self.assertRaises(RenderError):self.store.open_result("bob",alice)
        self.assertEqual(self.request("POST","/heartbeat",headers=self.headers).status_code,409)
    def test_lost_lease_never_exports(self):
        alice,bob,t=self.start()
        t.join(10);self.assertEqual(self.result,["failed"])
        self.assertEqual(self.store.get("alice",alice)["validatedFrames"],0)
        with self.assertRaises(RenderError):self.store.open_result("alice",alice)
        self.assertEqual(self.request("POST","/finish",headers=self.headers).status_code,409)
    def test_cancellation_never_exports(self):
        alice,bob,t=self.start()
        self.store.cancel("alice",alice)
        t.join(5);self.assertEqual(self.result,["cancelled"])
        self.assertEqual(self.request("POST","/finish",headers=self.headers).status_code,409)
        with self.assertRaises(RenderError):self.store.open_result("alice",alice)
if __name__=="__main__":unittest.main()
