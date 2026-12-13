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

 def test_fallback_price_gate_and_quality_rotation(self):
    os.environ["AI_CREDENTIAL_KEY"]=Fernet.generate_key().decode()
    from app import connect
    store=Store(connect)
    groq="openai/gpt-oss-20b";router="openai/gpt-oss-120b:free"
    with TestClient(app):
      store.config("groq",Settings(key="fake-groq-key-1234",models=[groq],enabled=True,free_attested=True,rpm=20,rpd=50))
      store.config("openrouter",Settings(key="fake-router-key-1234",models=[router],enabled=True,free_attested=True,rpm=20,rpd=50))
      calls=[]
      def fake(r):
        calls.append((r.url.host,r.url.path))
        if "groq.com" in r.url.host:return httpx.Response(429,headers={"retry-after":"120"})
        if r.url.path.endswith("/models"):
          return httpx.Response(200,json={"data":[{"id":router,"pricing":{"prompt":"0","completion":"0","request":"0"},"supported_parameters":["structured_outputs"]}]})
        req=json.loads(r.content);self.assertEqual(req["model"],router)
        self.assertEqual(req["provider"]["max_price"],{"prompt":0,"completion":0,"request":0})
        return httpx.Response(200,json={"model":router,"choices":[{"finish_reason":"stop","message":{"content":json.dumps(B)}}],"usage":{"cost":0,"prompt_tokens":12,"completion_tokens":22}})
      try:
        o=Orchestrator(store,httpx.MockTransport(fake))
        # Explicitly exercise 429, then fallback; actual candidate ordering is evidence-based.
        with self.assertRaisesRegex(AIError,"rate_limit"):
          o.call("groq",groq,"completo",make_prompt("Fallback",75,"completo"),lambda:False,False)
        self.assertNotIn(("groq",groq),store.candidates())
        r=o.generate({"mode":"economy","theme":"Fallback","duration":75},lambda:False)
        self.assertEqual(r["trace"][0]["provider"],"openrouter")
        self.assertEqual(len([x for x in calls if "groq.com" in x[0]]),1)
        store.config("groq",Settings(models=[groq],enabled=True,free_attested=True,rpm=20,rpd=50))
        def ok(r):
          if r.url.path.endswith("/models"):return fake(r)
          req=json.loads(r.content)
          return httpx.Response(200,json={"model":req["model"],"choices":[{"finish_reason":"stop","message":{"content":json.dumps(B)}}],"usage":{"cost":0,"prompt_tokens":2,"completion_tokens":3}})
        q=Orchestrator(store,httpx.MockTransport(ok)).generate({"mode":"quality","theme":"Quality rotation","duration":75},lambda:False)
        self.assertEqual(len(q["trace"]),4)
        self.assertEqual(q["distinct_providers"],2)
        self.assertNotEqual(q["trace"][0]["provider"],q["trace"][1]["provider"])
        def paid(r):
          if r.url.path.endswith("/models"):return httpx.Response(200,json={"data":[{"id":router,"pricing":{"prompt":"0","completion":"1"},"supported_parameters":["structured_outputs"]}]})
          self.fail("paid model request was sent")
        with self.assertRaisesRegex(AIError,"price_not_zero"):
          Orchestrator(store,httpx.MockTransport(paid)).call("openrouter",router,"completo",make_prompt("Paid",75,"completo"),lambda:False,False)
        self.assertNotIn(("openrouter",router),store.candidates())
      finally:
        store.delete("groq");store.delete("openrouter")
