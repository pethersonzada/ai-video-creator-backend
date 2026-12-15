import json, unittest
import httpx
from production import Request, Outline, Manifest, assert_outline, assert_episode, preserve_approved
from ai_multi import Orchestrator, AIError
from test_cinema_direction import sample, Store, GROQ, OPENROUTER

def outline():
    board=sample()
    return dict(title="Sinal no farol",arc="Uma investigação",cast=board["cast"],narratorVoice="pm_santa",world="city",genre="suspense",
        recurring_places=["Farol"],recurring_objects=["Rádio"],personalities=["Curiosa"],chronology="Uma noite",art_direction="Cartoon",
        episodes=[dict(title="Sinal",script="Alguém desligou a luz.",arc="Chegada",ending="Silêncio",continuity="Joana no painel")])
class ProductionTest(unittest.TestCase):
    def test_literal_source_and_canonical_cast(self):
        o=Outline.model_validate(outline())
        req=Request(operation="outline",category="suspense",theme="Farol",parts=1,script="Alguém desligou a luz.",duration=45)
        assert_outline(o,req)
        with self.assertRaises(ValueError):assert_outline(o,req.model_copy(update={"script":"Outro texto"}))
        from cinema_direction import DirectionBoard
        assert_episode(DirectionBoard.model_validate(sample()),o,0,45)
        altered=sample();altered["cast"][0]["suit"]="#ffffff"
        with self.assertRaises(ValueError):assert_episode(DirectionBoard.model_validate(altered),o,0,45)
    def test_approved_immutable_and_factual_gate(self):
        raw=dict(version=1,category="suspense",duration=45,seed=5,outline=outline(),episodes=[dict(id="episode-1",plan=outline()["episodes"][0],board=sample(),approved=True)])
        old=Manifest.model_validate(raw)
        with self.assertRaises(ValueError):preserve_approved(old,old.model_copy(update={"seed":6}))
        with self.assertRaises(ValueError):Manifest.model_validate(dict(raw,category="science"))
        preserve_approved(old,old)
    def test_real_transport_boundary_fixture(self):
        seen=[]
        idea=dict(title="Farol impossível",theme="Farol",hook="Uma luz",synopsis="Sinal desconhecido",characters=["Joana"],structure=["Chegada","Final"],art_direction="Cartoon",ending="Descoberta",claims=[])
        def send(req):
            body=json.loads(req.content);seen.append(body)
            return httpx.Response(200,json={"model":body["model"],"choices":[{"finish_reason":"stop","message":{"content":json.dumps(idea)}}],"usage":{"cost":0}})
        service=Orchestrator(Store(),httpx.MockTransport(send))
        result=service.generate({"production":{"operation":"idea","category":"science","history":["Farol antigo"]}},lambda:False)
        self.assertEqual(result["factual_status"],"unverified")
        self.assertEqual(result["production"],idea)
        self.assertEqual(seen[0]["response_format"]["type"],"json_object")
        self.assertIn("Farol antigo",seen[0]["messages"][1]["content"])
        service.generate({"production":{"operation":"idea","category":"science"}},lambda:False)
        self.assertEqual(len(seen),2)

    def test_scene_regeneration_cannot_change_other_scenes(self):
        from production import assert_scene
        from cinema_direction import DirectionBoard
        o=Outline.model_validate(outline())
        req=Request(operation="scene",category="suspense",theme="Farol",duration=45,outline=o,episode=0,scene=0,board=DirectionBoard.model_validate(sample()))
        valid=sample();shot=valid["scenes"][0]["shots"][0];shot["camera"]={**shot["camera"],"side":.4}
        assert_scene(DirectionBoard.model_validate(valid),req)
        valid["scenes"][1]["shots"][0]["camera"]["side"]=.2
        with self.assertRaises(ValueError):assert_scene(DirectionBoard.model_validate(valid),req)

    def test_configurable_parts_and_target_provider(self):
        from unittest.mock import patch
        from production import max_parts
        with patch.dict('os.environ',{'PRODUCTION_MAX_PARTS':'6'}):
            self.assertEqual(max_parts(),6)
            Request(operation='outline',category='suspense',theme='Farol',parts=6)
            with self.assertRaises(ValueError):Request(operation='outline',category='suspense',theme='Farol',parts=7)
        with patch.dict('os.environ',{'PRODUCTION_MAX_PARTS':'99'}):
            self.assertEqual(max_parts(),8)
        service=Orchestrator(Store(),httpx.MockTransport(lambda req: (_ for _ in ()).throw(AssertionError('No unexpected provider call'))))
        with patch.object(service.store,'candidates',return_value=[('groq',GROQ)]):
            with self.assertRaises(AIError):service.generate({'production':{'operation':'idea','category':'science','target':'openrouter'}},lambda:False)

    def test_full_prompt_limit_and_no_truncation(self):
        from production import prompts
        text="  Crie com todos os detalhes.\n"+"á"*2973
        text=text[:3000].ljust(3000,"x")
        req=Request(operation="outline",category="suspense",theme=text)
        self.assertEqual(json.loads(prompts(req)[1]["content"])["theme"],text)
        with self.assertRaises(ValueError):Request(operation="outline",category="suspense",theme=text+"x")

    def test_episode_prompt_has_lossless_spoken_lines(self):
        from production import prompts,screenplay_lines,norm
        source="A personagem caminha pelo corredor. "*70
        lines=screenplay_lines(source)
        self.assertEqual(norm(" ".join(lines)),norm(source))
        self.assertTrue(all(len(line)<=175 for line in lines))
        o=Outline.model_validate(outline())
        req=Request(operation="episode",category="suspense",theme="Farol",outline=o,episode=0,duration=45)
        data=json.loads(prompts(req)[1]["content"])
        self.assertEqual(data["required_lines"],["Alguém desligou a luz."])
