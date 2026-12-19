import io
import unittest
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
import android_delivery as m

OWNER="b5d12956-1f2e-4970-a968-dcf2fb153172"
class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.user={"id":OWNER,"admin":True}
        app=FastAPI()
        app.include_router(m.make_router(lambda:self.user))
        self.client=TestClient(app)
    def test_disabled_and_other_accounts(self):
        for owner,user in [("",self.user),(OWNER,{"id":OWNER,"admin":False}),
                           (OWNER,{"id":"other","admin":True}),("invalid",self.user)]:
            self.user=user
            with patch.dict("os.environ",{"AVC_ANDROID_RELEASE_OWNER":owner}),patch.object(m,"open_apk") as op:
                self.assertEqual(self.client.get("/api/android/releases/35").status_code,404)
                op.assert_not_called()
    def test_download(self):
        with patch.dict("os.environ",{"AVC_ANDROID_RELEASE_OWNER":OWNER}),patch.object(m,"open_apk",return_value=(io.BytesIO(b"fixture"),7)):
            r=self.client.get("/api/android/releases/35")
            self.assertEqual(r.status_code,200)
            self.assertEqual(r.content,b"fixture")
            self.assertEqual(r.headers["cache-control"],"no-store")
    def test_invalid_version(self):
        for v in (0,-1,True,2100000001,"../key"):
            with self.assertRaises(ValueError):m.open_apk(v)
    def test_missing(self):
        with patch.dict("os.environ",{"AVC_ANDROID_RELEASE_OWNER":OWNER}),patch.object(m,"open_apk",side_effect=OSError):
            self.assertEqual(self.client.get("/api/android/releases/35").status_code,404)
