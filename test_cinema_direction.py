import json
import unittest

import httpx

from ai_multi import AIError, CINEMA, Orchestrator, make_prompt, parse_board, payload

GROQ = "openai/gpt-oss-20b"
OPENROUTER = "meta/muse-ember-1.1:free"

def sample():
    cast = dict(id="joana", name="Joana", profile="operator", suit="#315661",
                skin="#b97758", hair="#282133", hairStyle="bun", voiceId="pf_dora")
    shot = dict(intent="Joana observa a estação", line="Alguém desligou a luz.", light="work",
                speaker="joana", camera=dict(format="close", subject="joana"),
                actors=[dict(id="joana", pose="listen", mood="worry", at=[0,0,1])],
                voiceDirection=dict(delivery="suspense",pauseMs=240))
    quiet = dict(shot, line="", silence=.7, speaker="narrator")
    return dict(version=2, kind="fiction", title="Sinal no farol", genre="suspense",
                duration=45, narratorVoice="pm_santa", cast=[cast],
                scenes=[dict(label="Exterior",stage="relay-yard",shots=[shot]),
                        dict(label="Painel",stage="relay-control",shots=[quiet])])

class Store:
    def __init__(self):
        self.calls=[]
        self.saved={}
    def candidates(self):
        return [("groq",GROQ),("openrouter",OPENROUTER)]
    def reserve(self,provider,model,stage):
        self.calls.append((provider,model,stage))
        return len(self.calls),"fixture-key"
    def finish(self,*args):
        return
    def cached(self,key):
        return self.saved.get(key)
    def cache(self,key,result):
        self.saved[key]=result

class CinemaTest(unittest.TestCase):
    def test_valid_board_round_trips(self):
        board=parse_board(json.dumps(sample()),CINEMA)
        self.assertEqual(board["cast"][0]["voiceId"],"pf_dora")
        self.assertEqual(board["scenes"][1]["shots"][0]["silence"],.7)
        self.assertEqual(parse_board(json.dumps(board),CINEMA),board)

    def test_unknown_code_person_and_voice_rejected(self):
        for key,value in (("speaker","missing"),("command","alert(1)"),
                          ("voiceDirection",{"delivery":"unknown"})):
            with self.subTest(field=key):
                board=sample()
                board["scenes"][0]["shots"][0][key]=value
                with self.assertRaises(AIError):parse_board(json.dumps(board),CINEMA)

    def test_legacy_prompt_and_price_limit(self):
        self.assertEqual(payload("groq",GROQ,[])["response_format"]["type"],"json_schema")
        data=payload("openrouter",OPENROUTER,make_prompt("mistério",45,"completo",contract=CINEMA),CINEMA)
        self.assertEqual(data["response_format"]["type"],"json_object")
        self.assertEqual(data["provider"]["max_price"],{"prompt":0,"completion":0,"request":0})
        self.assertIn("pauseMs",data["messages"][0]["content"])
    
    def test_v2_persistent_request_flows_through_both_reviewed_providers(self):
        seen=[]
        def send(req):
            if req.url.path.endswith("/models"):
                return httpx.Response(200,json={"data":[{
                    "id":OPENROUTER,"supported_parameters":["response_format"],
                    "pricing":{"prompt":"0","completion":"0","request":"0"},
                }]})
            body=json.loads(req.content)
            seen.append((req.url.host,body))
            return httpx.Response(200,json={"model":body["model"],"choices":[
                {"finish_reason":"stop","message":{"content":json.dumps(sample())}}],"usage":{"cost":0}})
        store=Store()
        service=Orchestrator(store,httpx.MockTransport(send))
        request={"theme":"Uma estação que fala","duration":45,"mode":"quality","contract":CINEMA}
        result=service.generate(request,lambda:False)
        self.assertEqual(result["contract"],CINEMA)
        self.assertEqual(result["distinct_providers"],2)
        self.assertEqual({host for host,_ in seen},{"api.groq.com","openrouter.ai"})
        self.assertTrue(all(body["response_format"]["type"]=="json_object" for _,body in seen))
        prior=len(seen)
        service.generate(request,lambda:False)
        self.assertEqual(len(seen),prior)

if __name__=="__main__":
    unittest.main()
