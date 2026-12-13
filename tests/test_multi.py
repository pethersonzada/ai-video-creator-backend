import json,os,unittest
from cryptography.fernet import Fernet
from ai_multi import parse_board,payload,free_catalog,AIError,Orchestrator,make_prompt,Store,Settings
from fastapi.testclient import TestClient
from app import app
from test_queue import headers
import httpx
B={"title":"Encontro","beats":[{"action":"react","narration":f"Um acontecimento original número {i}.","mood":"focus","camera":"medium"} for i in range(6)]}
class TestAI(unittest.TestCase):
 def test_guards(self):
    self.assertEqual(parse_board(json.dumps(B)),B)
    with self.assertRaises(AIError):parse_board('{"title":"a","title":"b"}')
    with self.assertRaises(AIError):payload("openrouter","openai/gpt-oss-120b",[])
    p=payload("openrouter","openai/gpt-oss-120b:free",[])
    self.assertEqual(p["provider"]["max_price"]["prompt"],0)
    self.assertFalse(p["provider"]["allow_fallbacks"])
    with self.assertRaises(AIError):free_catalog({"id":"x","pricing":{"prompt":"0","completion":"0.1"}},"x")
 def test_storage_and_http_mock(self):
    os.environ["AI_CREDENTIAL_KEY"]=Fernet.generate_key().decode()
    key="test-only-fake-key-12345"
    with TestClient(app) as c:
      self.assertEqual(c.get("/api/ai/providers").status_code,401)
      self.assertEqual(c.post("/api/ai/providers/groq",headers=headers,json={"key":key,"models":["openai/gpt-oss-20b"],"enabled":True}).status_code,422)
      self.assertEqual(c.post("/api/ai/providers/groq",headers=headers,json={"key":key,"models":["openai/gpt-oss-20b"],"enabled":True,"free_attested":True}).status_code,200)
      self.assertNotIn(key,c.get("/api/ai/providers",headers=headers).text)
      from app import connect
      store=Store(connect)
      with connect() as db:
        self.assertNotIn(key.encode(),bytes(db.execute("SELECT secret FROM ai_provider_config WHERE provider='groq'").fetchone()[0]))
      def fake(r):
        self.assertEqual(r.headers["Authorization"],"Bearer "+key)
        return httpx.Response(200,json={"choices":[{"finish_reason":"stop","message":{"content":json.dumps(B)}}],"usage":{"prompt_tokens":10,"completion_tokens":20}})
      router=Orchestrator(store,httpx.MockTransport(fake))
      result=router.generate({"mode":"economy","theme":"Teste","duration":75},lambda:False)
      self.assertEqual(result["board"],B)
      self.assertTrue(router.generate({"mode":"economy","theme":"Teste","duration":75},lambda:False)["trace"][0]["cache"])
      c.post("/api/ai/providers/groq/remove",headers=headers)
