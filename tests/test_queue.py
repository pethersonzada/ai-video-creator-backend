import os
import time
import unittest
import uuid
import psycopg
from fastapi.testclient import TestClient
from providers import validate_storyboard, InvalidStoryboard, ACTIVE

from app import app
TOKEN = "test-only-not-production-" + "x"*48
os.environ["OWNER_TOKEN"] = TOKEN
headers = {"Authorization":"Bearer "+TOKEN}
board={"title":"Teste","scenes":[{"lines":["A porta abriu."]},{"lines":["Ela entrou."]}]}

class Tests(unittest.TestCase):
    def test_validator(self):
        self.assertEqual(validate_storyboard(board),board)
        with self.assertRaises(InvalidStoryboard): validate_storyboard({"scenes":[{}]})
        self.assertNotIn("chatgpt",ACTIVE)

    def test_auth_queue_persistence_and_restart(self):
        with TestClient(app) as client:
            self.assertEqual(client.get("/ready").status_code,200)
            self.assertEqual(client.get("/api/jobs").status_code,401)
            self.assertEqual(client.post("/api/jobs",headers=headers,json={"provider":"chatgpt"}).status_code,503)
            r=client.post("/api/jobs",headers=headers,json={"provider":"assisted","storyboard":board})
            self.assertEqual(r.status_code,202)
            jid=r.json()["id"]
            for _ in range(100):
                data=client.get("/api/jobs/"+jid,headers=headers).json()
                if data["status"]=="succeeded": break
                time.sleep(.05)
            self.assertEqual(data["status"],"succeeded")
            self.assertEqual(data["result"],board)
            self.assertEqual(client.post("/api/projects",headers=headers,json={"title":"Teste","storyboard":board}).status_code,201)
        interrupted=uuid.uuid4()
        with psycopg.connect(os.environ["DATABASE_URL"]) as db:
            db.execute("INSERT INTO video_jobs(id,provider,request,status) VALUES (%s,'assisted','{}','running')",(interrupted,))
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/jobs/"+str(interrupted),headers=headers).json()["status"],"interrupted")
            self.assertEqual(client.get("/api/jobs/"+jid,headers=headers).json()["result"],board)
            self.assertEqual(client.post("/api/jobs/"+jid+"/cancel",headers=headers).json()["status"],"succeeded")

if __name__=="__main__":
    unittest.main()
