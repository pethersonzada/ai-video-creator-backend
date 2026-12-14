"""Provider failures simulated locally. No network or credentials."""
import unittest,json
import httpx
from ai_multi import AIError, Orchestrator
from test_cinema_direction import Store,GROQ

REQ={"production":{"operation":"idea","category":"suspense","target":"groq"}}
IDEA=dict(title="Sinal no farol",theme="Farol",hook="Uma luz",synopsis="Sinal",characters=["Joana"],structure=["Chegada","Fim"],art_direction="Cartoon",ending="Descoberta",claims=[])
class RecordingStore(Store):
    def __init__(self):
        super().__init__()
        self.outcomes=[]
    def finish(self,id,p,status,*args):
        self.outcomes.append(status)

class StageDiagnostics(unittest.TestCase):
    def test_error_codes_and_bounded_retries(self):
        for case,code,count in (("timeout","provider_timeout",2),(401,"auth_failed",1),(429,"rate_limit",1),(402,"billing_blocked",1),("invalid","invalid_provider_response",2)):
            with self.subTest(case=case):
                store=RecordingStore()
                def send(req):
                    self.assertEqual(req.url.host,"api.groq.com")
                    if case=="timeout":raise httpx.ReadTimeout("fixture",request=req)
                    if case=="invalid":return httpx.Response(200,content=b"not json")
                    return httpx.Response(case,json={})
                service=Orchestrator(store,httpx.MockTransport(send))
                with self.assertRaises(AIError) as cm:service.generate(REQ,lambda:False)
                self.assertEqual(cm.exception.code,code)
                self.assertEqual(store.outcomes,[code]*count)
                self.assertEqual(len(store.calls),count)
    def test_selected_provider_retry_recovers(self):
        store=RecordingStore()
        def send(req):
            if len(store.calls)==1:raise httpx.ReadTimeout("fixture",request=req)
            return httpx.Response(200,json={"model":GROQ,"choices":[{"finish_reason":"stop","message":{"content":json.dumps(IDEA)}}]})
        result=Orchestrator(store,httpx.MockTransport(send)).generate(REQ,lambda:False)
        self.assertEqual(result["production"],IDEA)
        self.assertEqual(store.outcomes,["provider_timeout","ok"])
