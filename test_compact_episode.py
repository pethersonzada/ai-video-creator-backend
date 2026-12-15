"""Compact direction transport regression. No real provider requests or credentials."""
import json, unittest
import httpx
from ai_multi import AIError, Orchestrator, EPISODE_DIRECTION, parse_board, payload
from production import Request, Outline, EpisodeDirection, compile_episode_direction, compact_episode_prompts, episode_lines, norm, assert_episode
from test_production import outline
from test_cinema_direction import Store, GROQ
from cinema_direction import DirectionBoard

def request():
    o=outline()
    o["episodes"][0]["script"]="O telefone toca. Joana olha para a porta. Uma voz anuncia o perigo. Ela recua."
    return Request(operation="episode",category="suspense",theme="Uma mensagem do futuro",outline=Outline.model_validate(o),episode=0,duration=45)

def plan():
    base={"intent":"Joana escuta o aviso","lineIndex":0,"light":"emergency","actors":[{"index":0,"pose":"listen","mood":"worry"}],
          "camera":"close","props":[{"id":"phone","at":[0,0,1],"display":"incoming"}],"sounds":[{"at":0,"sound":"ring"}]}
    nextshot={**base,"intent":"Joana recua diante da porta","lineIndex":1,"camera":"wide","actors":[{"index":0,"pose":"walk","mood":"fear","to":[0,0,2]}],"props":[{"id":"roomdoor","at":[0,0,3]}],"sounds":[{"at":0.5,"sound":"knock"}]}
    return {"scenes":[{"label":"O aviso","stage":"room","shots":[base]},{"label":"A porta","stage":"hall","shots":[nextshot]}]}

class CompactEpisodeTest(unittest.TestCase):
    def test_compiler_preserves_approved_script_and_cast(self):
        req=request();p=EpisodeDirection.model_validate(plan())
        board=compile_episode_direction(p,req)
        assert_episode(board,req.outline,0,45)
        self.assertEqual(board.cast,req.outline.cast)
        self.assertEqual(board.scenes[0].shots[0].props[0].id,"phone")
        self.assertEqual(board.scenes[1].shots[0].sounds[0].sound,"knock")
        self.assertEqual(norm(" ".join(s.line for c in board.scenes for s in c.shots)),norm(req.outline.episodes[0].script))
        self.assertEqual(board.narratorVoice,req.outline.narratorVoice)

    def test_invalid_plan_never_fabricates_or_drops_script(self):
        req=request()
        for mutation in ("duplicate","missing","actor","camera"):
            with self.subTest(mutation=mutation):
                data=plan()
                shot=data["scenes"][1]["shots"][0]
                if mutation=="duplicate":shot["lineIndex"]=0
                if mutation=="missing":shot.update(lineIndex=-1,silence=0.7)
                if mutation=="actor":shot["actors"][0]["index"]=3
                if mutation=="camera":shot["camera"]="detail"
                with self.assertRaises(ValueError):compile_episode_direction(EpisodeDirection.model_validate(data),req)
        data=plan();data["cast"]=[]
        with self.assertRaises(AIError):parse_board(json.dumps(data),EPISODE_DIRECTION)

    def test_real_transport_boundary_one_call_returns_existing_api_contract(self):
        req=request();seen=[]
        def send(r):
            body=json.loads(r.content);seen.append(body)
            return httpx.Response(200,json={"model":body["model"],"choices":[{"finish_reason":"stop","message":{"content":json.dumps(plan())}}],"usage":{}})
        store=Store();service=Orchestrator(store,httpx.MockTransport(send))
        result=service.generate_production({"production":req.model_dump()},lambda:False)
        self.assertEqual(len(seen),1)
        self.assertEqual(result["operation"],"episode")
        self.assertEqual(result["budget_usd"],0)
        board=DirectionBoard.model_validate(result["production"])
        assert_episode(board,req.outline,0,45)
        self.assertEqual(seen[0]["response_format"]["type"],"json_schema")
        self.assertTrue(seen[0]["response_format"]["json_schema"]["strict"])
        self.assertIn("lineIndex",seen[0]["messages"][0]["content"])
        self.assertEqual(sum(m["role"]=="system" for m in seen[0]["messages"]),1)

    def test_groq_strict_schema_closes_every_object_and_pins_prop_ids(self):
        req=request()
        data=payload("groq",GROQ,compact_episode_prompts(req),EPISODE_DIRECTION)
        schema=data["response_format"]["json_schema"]["schema"]
        def check(s):
            if s.get("type")=="object":
                self.assertFalse(s["additionalProperties"])
                self.assertEqual(set(s["required"]),set(s["properties"]))
                for item in s["properties"].values():check(item)
            elif s.get("type")=="array":check(s["items"])
            elif "anyOf" in s:
                for item in s["anyOf"]:check(item)
        check(schema)
        shot=schema["properties"]["scenes"]["items"]["properties"]["shots"]["items"]["properties"]
        ids=shot["props"]["items"]["properties"]["id"]["enum"]
        self.assertIn("roomdoor",ids)
        self.assertIn("phone",ids)
        self.assertNotIn("door",ids)
        self.assertEqual(shot["lineIndex"]["enum"],[-1,0,1])
        self.assertEqual(shot["actors"]["items"]["properties"]["index"]["enum"],[0])
        self.assertIn({"type":"null"},shot["focusProp"]["anyOf"])
        bad=plan();bad["scenes"][1]["shots"][0]["props"][0]["id"]="door"
        with self.assertRaises(AIError) as exc:parse_board(json.dumps(bad),EPISODE_DIRECTION)
        self.assertIn("scenes.1.shots.0.props.0.id:literal_error",exc.exception.issues)
        # Fallback remains zero-price JSON mode and still validates the same contract.
        from ai_multi import OPENROUTER_CURRENT
        fallback=payload("openrouter",OPENROUTER_CURRENT[0],compact_episode_prompts(req),EPISODE_DIRECTION)
        self.assertEqual(fallback["response_format"]["type"],"json_object")
        self.assertEqual(fallback["provider"]["max_price"],{"prompt":0,"completion":0,"request":0})

    def test_prompt_anchors_short_and_long_scripts(self):
        req=request()
        content=json.loads(compact_episode_prompts(req)[1]["content"])
        self.assertEqual([x["index"] for x in content["lines"]],[0,1])
        self.assertEqual(norm(" ".join(x["text"] for x in content["lines"])),norm(req.outline.episodes[0].script))
        source="A personagem caminha pelo corredor. "*70
        self.assertEqual(norm(" ".join(episode_lines(source))),norm(source))
        self.assertTrue(all(len(x)<=175 for x in episode_lines(source)))
        self.assertEqual(payload("groq",GROQ,[],EPISODE_DIRECTION)["reasoning_effort"],"low")

if __name__=="__main__":unittest.main()
