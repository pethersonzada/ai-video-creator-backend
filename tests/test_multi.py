import base64,json,os,unittest
import httpx
from fastapi.testclient import TestClient
from app import app,connect,store_for
from accounts import Accounts
from ai_multi import parse_board,payload,free_catalog,AIError,Orchestrator,make_prompt
from test_queue import accounts
B={"title":"Encontro","beats":[{"action":"react","narration":f"Acontecimento original número {i}.","mood":"focus","camera":"medium"} for i in range(6)]}
MODEL="openai/gpt-oss-20b"
class TestAI(unittest.TestCase):
 def test_guards(self):
    self.assertEqual(parse_board(json.dumps(B)),B)
    with self.assertRaises(AIError):parse_board('{"title":"a","title":"b"}')
    with self.assertRaises(AIError):payload("openrouter","openai/gpt-oss-120b",[])
    p=payload("openrouter","openai/gpt-oss-120b:free",[])
    self.assertEqual(p["provider"]["max_price"]["prompt"],0)
    self.assertFalse(p["provider"]["allow_fallbacks"])
    with self.assertRaises(AIError):free_catalog({"id":"x","pricing":{"prompt":"0","completion":"0.1"}},"x")
 def test_byok_isolation_and_crypto(self):
    os.environ["BYOK_MASTER_KEY"]=base64.b64encode(os.urandom(32)).decode()
    with TestClient(app) as c:
      a,b=accounts(c)
      ua=Accounts(connect).authenticate(a["Authorization"])["id"]
      ub=Accounts(connect).authenticate(b["Authorization"])["id"]
      sa,sb=store_for(ua),store_for(ub)
      ka="fake-key-alice-123456";kb="fake-key-bob-123456"
      def config(h,k):return c.post("/api/ai/providers/groq",headers=h,json={"key":k,"models":[MODEL],"enabled":True,"free_attested":True})
      self.assertEqual(config(a,ka).status_code,200)
      self.assertFalse(c.get("/api/ai/providers",headers=b).json()["providers"][0]["configured"])
      self.assertEqual(config(b,kb).status_code,200)
      with sa.connect() as db:
        rows=db.execute("SELECT account_id,secret FROM byok_provider_config").fetchall()
        self.assertEqual(len(rows),1);self.assertEqual(rows[0][0],ua);cipher=bytes(rows[0][1])
        self.assertNotIn(ka.encode(),cipher)
        self.assertEqual(db.execute("SELECT count(*) FROM byok_provider_config WHERE account_id=%s",(ub,)).fetchone()[0],0)
      self.assertEqual(sa.decrypt("groq",cipher),ka)
      self.assertNotEqual(sa.encrypt("groq",ka),sa.encrypt("groq",ka))
      with self.assertRaises(AIError):sb.decrypt("groq",cipher)
      with self.assertRaises(AIError):sa.decrypt("cerebras",cipher)
      with self.assertRaises(AIError):sa.decrypt("groq",cipher[:-1]+bytes([cipher[-1]^1]))
      with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM byok_provider_config").fetchone()[0],0)
      calls=[]
      def fake(r):
        calls.append(r.headers["Authorization"])
        return httpx.Response(200,json={"choices":[{"finish_reason":"stop","message":{"content":json.dumps(B)}}],"usage":{"prompt_tokens":10,"completion_tokens":20}})
      ra=Orchestrator(sa,httpx.MockTransport(fake));rb=Orchestrator(sb,httpx.MockTransport(fake))
      req={"mode":"economy","theme":"Tenant isolation","duration":75}
      self.assertEqual(ra.generate(req,lambda:False)["board"],B)
      self.assertTrue(ra.generate(req,lambda:False)["trace"][0]["cache"])
      self.assertFalse(rb.generate(req,lambda:False)["trace"][0]["cache"])
      self.assertEqual(calls,["Bearer "+ka,"Bearer "+kb])
      self.assertEqual(len(c.get("/api/ai/usage",headers=a).json()),1)
      self.assertEqual(len(c.get("/api/ai/usage",headers=b).json()),1)
      for h in (a,b):
        resp=c.get("/api/ai/providers",headers=h)
        self.assertNotIn(ka,resp.text);self.assertNotIn(kb,resp.text)
        self.assertEqual(resp.headers["cache-control"],"no-store")
      self.assertEqual(config(a,"fake-replacement-12345").status_code,200)
      self.assertFalse(ra.generate(req,lambda:False)["trace"][0]["cache"])
      self.assertEqual(calls[-1],"Bearer fake-replacement-12345")
      c.post("/api/ai/providers/groq/remove",headers=a)
      self.assertFalse(sa.candidates());self.assertTrue(sb.candidates())
      with self.assertRaises(AIError):ra.generate(req,lambda:False)
      c.post("/api/ai/providers/groq/remove",headers=b)
