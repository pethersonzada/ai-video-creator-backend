import os,time,unittest,base64
from fastapi.testclient import TestClient
from app import app
from providers import validate_storyboard,InvalidStoryboard,ACTIVE
TOKEN="test-legacy-"+"x"*40
os.environ["OWNER_TOKEN"]=TOKEN
os.environ["BYOK_BOOTSTRAP_TOKEN"]=TOKEN
os.environ.setdefault("BYOK_MASTER_KEY",base64.b64encode(os.urandom(32)).decode())
BOARD={"title":"Teste","scenes":[{"lines":["A porta abriu."]},{"lines":["Ela entrou."]}]}
def auth(token):return {"Authorization":"Bearer "+token}
def accounts(client):
    a=client.post("/api/auth/register",json={"username":"alice","password":"test password alice 123","invite":TOKEN})
    if a.status_code!=201:a=client.post("/api/auth/login",json={"username":"alice","password":"test password alice 123"})
    assert a.status_code in (200,201),a.text
    ha=auth(a.json()["token"])
    b=client.post("/api/auth/login",json={"username":"bob","password":"test password bob 12345"})
    if b.status_code!=200:
        invite=client.post("/api/auth/invite",headers=ha).json()["invite"]
        b=client.post("/api/auth/register",json={"username":"bob","password":"test password bob 12345","invite":invite})
    assert b.status_code in (200,201),b.text
    return ha,auth(b.json()["token"])
class Tests(unittest.TestCase):
    def test_validator(self):
        self.assertEqual(validate_storyboard(BOARD),BOARD)
        with self.assertRaises(InvalidStoryboard):validate_storyboard({"scenes":[{}]})
        self.assertNotIn("chatgpt",ACTIVE)
    def test_accounts_projects_jobs_and_logout(self):
        with TestClient(app) as c:
            a,b=accounts(c)
            self.assertEqual(c.get("/ready").status_code,200)
            self.assertEqual(c.post('/api/auth/login',headers={'Origin':'https://evil.invalid'},json={'username':'alice','password':'test password alice 123'}).status_code,403)
            self.assertEqual(c.post('/api/auth/login',headers={'Origin':'https://ai-video-creator-pearl.vercel.app'},json={'username':'alice','password':'test password alice 123'}).status_code,200)
            self.assertEqual(c.get("/api/projects",headers=auth(TOKEN)).status_code,401)
            self.assertEqual(c.post("/api/auth/invite",headers=b).status_code,403)
            self.assertEqual(c.post("/api/auth/register",json={"username":"mallory","password":"password mallory 12345","invite":TOKEN}).status_code,403)
            p=c.post("/api/projects",headers=a,json={"title":"Alice only","storyboard":BOARD})
            self.assertEqual(p.status_code,201,p.text);pid=p.json()["id"]
            self.assertEqual(c.get("/api/projects/"+str(pid),headers=b).status_code,404)
            self.assertNotIn("Alice only",c.get("/api/projects",headers=b).text)
            self.assertEqual(c.post("/api/jobs",headers=a,json={"provider":"chatgpt"}).status_code,503)
            r=c.post("/api/jobs",headers=a,json={"provider":"assisted","storyboard":BOARD})
            self.assertEqual(r.status_code,202,r.text);jid=r.json()["id"]
            self.assertEqual(c.get("/api/jobs/"+jid,headers=b).status_code,404)
            self.assertEqual(c.post("/api/jobs/"+jid+"/cancel",headers=b).status_code,404)
            self.assertNotIn(jid,c.get("/api/jobs",headers=b).text)
            for _ in range(100):
                data=c.get("/api/jobs/"+jid,headers=a).json()
                if data["status"]=="succeeded":break
                time.sleep(.05)
            self.assertEqual(data["status"],"succeeded");self.assertEqual(data["result"],BOARD)
            self.assertEqual(c.post("/api/auth/logout",headers=b).status_code,200)
            self.assertEqual(c.get("/api/projects",headers=b).status_code,401)
