"""Candidate acceptance on PostgreSQL and the real API/worker; only provider HTTP is simulated."""
import os, json, time, base64, unittest
from pathlib import Path
from unittest.mock import patch
import psycopg, httpx
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from test_cinema_direction import sample, GROQ, OPENROUTER
from test_production import outline
import app as api
from ai_multi import Orchestrator

ADMIN=os.environ["CANDIDATE_ADMIN"]
RUNTIME=os.environ["DATABASE_URL"]
WEB="https://ai-video-creator-pearl.vercel.app"
ANDROID="https://localhost"
PASS="fixture-password-12345"
BOARD={"title":"Legacy","scenes":[{"lines":["A porta abriu."]},{"lines":["Ela entrou."]}]}
IDEA=dict(title="Sinal no farol",theme="Farol",hook="Uma luz",synopsis="Sinal",characters=["Joana"],structure=["Chegada","Fim"],art_direction="Cartoon",ending="Descoberta",claims=[])
def headers(token,origin=ANDROID):return {"Authorization":"Bearer "+token,"Origin":origin}
class Candidate(unittest.TestCase):
 def test_upgrade_and_complete_contract(self):
    with psycopg.connect(ADMIN,autocommit=True) as db:
      for path in ("001_projects.sql","002_video_jobs.sql","003_ai_providers.sql","004_byok.sql"):
        db.execute(Path(path).read_text())
      db.execute("CREATE ROLE candidate_runtime LOGIN PASSWORD 'test-runtime' NOSUPERUSER NOBYPASSRLS")
      db.execute("GRANT SELECT,INSERT,UPDATE,DELETE ON accounts,account_sessions,account_invites,auth_attempts,projects,video_jobs,byok_provider_config,byok_calls,byok_cache,byok_ratings TO candidate_runtime")
      db.execute("GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO candidate_runtime")
      # Mimic an already-installed BYOK account with a legacy project before new migrations.
      from accounts import HASH
      import uuid
      uid=uuid.uuid4()
      db.execute("INSERT INTO accounts(id,username,password_hash,admin) VALUES(%s,'owner',%s,true)",(uid,HASH.hash(PASS)))
      pid=db.execute("INSERT INTO projects(account_id,title,storyboard) VALUES(%s,'Existing project',%s) RETURNING id",(uid,Jsonb(BOARD))).fetchone()[0]
      for _ in range(2):
        for path in ("005_production.sql","006_google_oidc.sql","007_account_identity.sql","008_task_recovery.sql"):db.execute(Path(path).read_text())
      db.execute("GRANT SELECT,INSERT,UPDATE,DELETE ON external_identities,oauth_transactions,oauth_enrollments,production_series,production_ideas TO candidate_runtime")
      db.execute("GRANT SELECT,INSERT ON job_events TO candidate_runtime")
      db.execute("GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO candidate_runtime")
    seen=[]
    def transport(req):
      if req.url.path.endswith("/models"):
        return httpx.Response(200,json={"data":[{"id":OPENROUTER,"pricing":{"prompt":"0","completion":"0","request":"0"},"supported_parameters":["response_format"]}]})
      body=json.loads(req.content);seen.append(req.url.host)
      assert req.headers["Authorization"]=="Bearer fixture-key-not-real"
      raw=json.loads(body["messages"][1]["content"])
      op=raw["operation"]
      data=IDEA if op=="idea" else outline() if op=="outline" else sample()
      if op=="outline":
        data["episodes"]=[dict(data["episodes"][0],title="Parte "+str(i+1)) for i in range(raw["parts"])]
      if op=="scene":data=raw["board"];data["scenes"][raw["scene"]]["shots"][0]["camera"]["side"]=0.4
      return httpx.Response(200,json={"model":body["model"],"choices":[{"finish_reason":"stop","message":{"content":json.dumps(data)}}],"usage":{"cost":0,"prompt_tokens":100,"completion_tokens":50}})
    source_jobs = {}
    def job(c,h,body):
      r=c.post("/api/production/jobs",headers=h,json=body);self.assertEqual(r.status_code,202,r.text)
      ident=r.json()["id"]
      for _ in range(200):
        result=c.get("/api/jobs/"+ident,headers=h).json()
        if result["status"] not in ("queued","running"):break
        time.sleep(.05)
      self.assertEqual(result["status"],"succeeded",result);self.assertEqual(result["stage"],body["operation"])
      if body["operation"] in ("episode","scene"):
        context=result["directionContext"]
        self.assertEqual(context["outline"],body["outline"])
        self.assertEqual(context["episode"],body["episode"])
        self.assertNotIn("board",context)
        self.assertNotIn("fixture-key",json.dumps(context))
        if body["operation"]=="episode":source_jobs[body["episode"]]=ident
        else:source_jobs["scene"]=ident
      return result["result"]
    with patch.object(api,"Orchestrator",side_effect=lambda store:Orchestrator(store,httpx.MockTransport(transport))),TestClient(api.app) as c:
      self.assertEqual(c.get("/ready").json(),{"status":"ready","release":"cinema-production-v1"})
      for origin in (WEB,ANDROID):
        r=c.options("/api/auth/login",headers={"Origin":origin,"Access-Control-Request-Method":"POST","Access-Control-Request-Headers":"authorization,content-type"})
        self.assertEqual(r.status_code,200);self.assertEqual(r.headers["access-control-allow-origin"],origin)
      self.assertEqual(c.post("/api/auth/login",headers={"Origin":"https://evil.invalid"},json={"username":"owner","password":PASS}).status_code,403)
      r=c.post("/api/auth/login",headers={"Origin":ANDROID},json={"username":"owner","password":PASS});self.assertEqual(r.status_code,200,r.text)
      token=r.json()["token"];h=headers(token)
      self.assertEqual(c.get("/api/auth/status",headers=h).json()["accountId"],str(uid))
      self.assertEqual(c.get("/api/production/capabilities",headers=h).json()["contract"],"cinema-production-v1")
      self.assertEqual(c.get(f"/api/projects/{pid}",headers=h).json()["storyboard"],BOARD)
      self.assertEqual(c.post("/api/auth/register",json={"username":"other","password":PASS,"invite":"invalid"}).status_code,403)
      r=c.post("/api/auth/invite",headers=h,json={});self.assertEqual(r.status_code,200,r.text);invite=r.json()["invite"]
      r=c.post("/api/auth/register",json={"username":"other@example.test","display_name":"Outra Pessoa","password":PASS,"invite":invite});self.assertEqual(r.status_code,201,r.text)
      other=headers(r.json()["token"])
      self.assertEqual(c.get("/api/auth/status",headers=other).json()["email"],"other@example.test")
      self.assertEqual(c.post("/api/auth/login",json={"username":"OTHER@example.test","password":PASS}).status_code,200)
      self.assertEqual(c.post("/api/auth/register",json={"username":"duplicate@example.test","display_name":"Teste","password":PASS,"invite":invite}).status_code,403)
      self.assertEqual(c.get(f"/api/projects/{pid}",headers=other).status_code,404)
      for provider,model in (("groq",GROQ),("openrouter",OPENROUTER)):
        r=c.post("/api/ai/providers/"+provider,headers=h,json={"key":"fixture-key-not-real","models":[model],"enabled":True,"free_attested":True,"rpm":20,"rpd":50})
        self.assertEqual(r.status_code,200,r.text)
        result=job(c,h,{"operation":"idea","category":"suspense","target":provider})
        self.assertEqual(result["provider"],provider);self.assertEqual(result["production"],IDEA)
      self.assertNotIn("fixture-key-not-real",c.get("/api/ai/providers",headers=h).text)
      self.assertFalse(any(p["configured"] for p in c.get("/api/ai/providers",headers=other).json()["providers"] if "configured" in p))
      self.assertEqual(seen,["api.groq.com","openrouter.ai"])
      with psycopg.connect(ADMIN) as db:
        original=db.execute("SELECT secret FROM byok_provider_config WHERE account_id=%s AND provider='groq'",(uid,)).fetchone()[0]
      r=c.post("/api/ai/providers/groq",headers=h,json={"models":[],"enabled":False})
      self.assertEqual(r.status_code,200,r.text)
      p=next(p for p in c.get("/api/ai/providers",headers=h).json()["providers"] if p["id"]=="groq")
      self.assertTrue(p["configured"]);self.assertFalse(p["enabled"]);self.assertEqual(p["models"],[])
      with psycopg.connect(ADMIN) as db:
        self.assertEqual(db.execute("SELECT secret FROM byok_provider_config WHERE account_id=%s AND provider='groq'",(uid,)).fetchone()[0],original)
      r=c.post("/api/ai/providers/groq",headers=h,json={"models":[],"enabled":True,"free_attested":True})
      self.assertEqual(r.status_code,422);self.assertEqual(r.json()["detail"],"enabled_requires_model")
      self.assertEqual(c.post("/api/ai/providers/groq",headers=other,json={"models":[],"enabled":False}).status_code,200)
      p=next(p for p in c.get("/api/ai/providers",headers=other).json()["providers"] if p["id"]=="groq")
      self.assertFalse(p["configured"])
      self.assertEqual(c.post("/api/ai/providers/groq",headers=h,json={"models":[GROQ],"enabled":True,"free_attested":True,"rpm":20,"rpd":50}).status_code,200)
      key=str(uuid.uuid4())
      idem={**h,"Idempotency-Key":key}
      body={"operation":"idea","category":"suspense","target":"groq"}
      before=len(seen)
      first=c.post("/api/production/jobs",headers=idem,json=body)
      self.assertEqual(first.status_code,202,first.text)
      jid=first.json()["id"]
      def await_status(ident,want,auth=h):
        for _ in range(200):
          response=c.get("/api/jobs/"+ident,headers=auth)
          self.assertEqual(response.status_code,200,response.text)
          value=response.json()
          if value["status"]==want:return value
          time.sleep(.05)
        self.fail("Unexpected terminal job status "+value["status"])
      result=await_status(jid,"succeeded")
      duplicate=c.post("/api/production/jobs",headers=idem,json=body)
      self.assertEqual(duplicate.status_code,202,duplicate.text)
      self.assertEqual(duplicate.json()["id"],jid)
      self.assertEqual(len(seen),before+1)
      self.assertEqual(result["attempt"],1)
      self.assertEqual(c.post("/api/production/jobs",headers=idem,json={**body,"category":"horror"}).status_code,409)
      isolated=c.post("/api/jobs",headers={**other,"Idempotency-Key":key},json={"provider":"assisted","storyboard":BOARD})
      self.assertEqual(isolated.status_code,202,isolated.text);self.assertNotEqual(isolated.json()["id"],jid)
      await_status(isolated.json()["id"],"succeeded",other)
      self.assertEqual(c.get("/api/jobs/"+jid,headers=other).status_code,404)
      resume_key={"Idempotency-Key":str(uuid.uuid4())}
      self.assertEqual(c.post("/api/jobs/"+jid+"/resume",headers={**h,**resume_key},json={}).status_code,409)
      self.assertEqual(c.post("/api/jobs/"+jid+"/resume",headers={**other,**resume_key},json={}).status_code,404)
      interrupted=uuid.uuid4()
      with psycopg.connect(ADMIN) as db:
        db.execute("INSERT INTO video_jobs(id,account_id,provider,request,status,error_code,attempt) VALUES(%s,%s,'assisted',%s,'interrupted','restart',1)",(interrupted,uid,Jsonb({"storyboard":BOARD})))
      r=c.post("/api/jobs/"+str(interrupted)+"/resume",headers={**h,**resume_key},json={})
      self.assertEqual(r.status_code,202,r.text)
      done=await_status(str(interrupted),"succeeded")
      self.assertEqual(done["result"],BOARD);self.assertEqual(done["attempt"],2)
      self.assertEqual(c.post("/api/jobs/"+str(interrupted)+"/resume",headers={**h,**resume_key},json={}).json()["id"],str(interrupted))
      self.assertEqual(c.post("/api/jobs/"+str(interrupted)+"/resume",headers={**h,"Idempotency-Key":str(uuid.uuid4())},json={}).status_code,409)
      events=c.get("/api/jobs/events",headers=h).json()
      own=[e["status"] for e in events["events"] if e["jobId"]==jid]
      self.assertEqual(own,["queued","running","succeeded"])
      resumed=[e["status"] for e in events["events"] if e["jobId"]==str(interrupted)]
      self.assertEqual(resumed,["interrupted","queued","running","succeeded"])
      self.assertNotIn(isolated.json()["id"],[e["jobId"] for e in events["events"]])
      self.assertNotIn(jid,[e["jobId"] for e in c.get("/api/jobs/events",headers=other).json()["events"]])
      self.assertEqual(c.get("/api/jobs/events",headers=h,params={"after":events["nextCursor"]}).json()["events"],[])
      self.assertNotIn("storyboard",events["events"][0].keys())
      self.assertNotIn("fixture-key",json.dumps(events))

      req={"category":"suspense","theme":"Farol","duration":45,"parts":3,"narrator":"pm_santa","genre":"suspense","target":"groq"}
      source=" ".join(["Alguém desligou a luz."]*3)
      o=job(c,h,{**req,"operation":"outline","script":source})["production"]
      episodes=[]
      for i,plan in enumerate(o["episodes"]):
        board=job(c,h,{**req,"operation":"episode","outline":o,"episode":i})["production"]
        self.assertEqual(board["cast"],o["cast"])
        episodes.append({"id":"episode-"+str(i+1),"plan":plan,"board":board,"approved":i==0})
      # The native library can save/reopen a completed storyboard, rename without
      # changing its content, remove only the library copy, and save it again.
      self.assertTrue(c.get("/api/production/capabilities",headers=h).json()["projectLibrary"])
      save_url="/api/jobs/"+source_jobs[0]+"/project"
      self.assertEqual(c.post(save_url,headers=other,json={}).status_code,404)
      self.assertEqual(c.post(save_url,json={}).status_code,401)
      saved_project=c.post(save_url,headers=h,json={})
      self.assertEqual(saved_project.status_code,201,saved_project.text)
      saved_project=saved_project.json();project_id=saved_project["id"]
      self.assertEqual(c.post(save_url,headers=h,json={}).json(),saved_project)
      project_url="/api/projects/"+str(project_id)
      self.assertEqual(c.get(project_url,headers=h).json()["storyboard"],episodes[0]["board"])
      self.assertEqual(c.get(project_url,headers=other).status_code,404)
      rename={"expectedTitle":saved_project["title"],"title":"Farol revisado"}
      self.assertEqual(c.post(project_url+"/rename",headers=other,json=rename).status_code,404)
      self.assertEqual(c.post(project_url+"/rename",headers=h,json=rename).status_code,200)
      self.assertEqual(c.post(project_url+"/rename",headers=h,json=rename).status_code,200)
      self.assertEqual(c.post(project_url+"/rename",headers=h,json={**rename,"title":"Nome obsoleto"}).status_code,409)
      self.assertEqual(c.get(project_url,headers=h).json()["storyboard"],episodes[0]["board"])
      self.assertEqual(c.post(save_url,headers=h,json={}).json()["title"],"Farol revisado")
      removal={"expectedTitle":"Farol revisado"}
      self.assertEqual(c.post(project_url+"/remove",headers=other,json=removal).status_code,404)
      self.assertEqual(c.post(project_url+"/remove",headers=h,json={"expectedTitle":"Obsoleto"}).status_code,409)
      self.assertEqual(c.post("/api/projects/"+str(pid)+"/remove",headers=h,json={"expectedTitle":"Existing project"}).status_code,409)
      self.assertEqual(c.post(project_url+"/remove",headers=h,json=removal).status_code,200)
      self.assertEqual(c.get(project_url,headers=h).status_code,404)
      self.assertEqual(c.get("/api/jobs/"+source_jobs[0],headers=h).json()["result"]["production"],episodes[0]["board"])
      restored=c.post(save_url,headers=h,json={})
      self.assertEqual(restored.status_code,201,restored.text)
      self.assertEqual(c.get("/api/projects/"+str(restored.json()["id"]),headers=h).json()["storyboard"],episodes[0]["board"])
      print("PASS: directed project save, duplicate retry, owner rename, stale-write guard, recoverable library removal, legacy preservation")
      # Optional real-media acceptance on the free CI runner: the source is the actual
      # authenticated API job above, never an arbitrary client-provided storyboard.
      if os.environ.get("AVC_TEST_RENDER_CHECKOUT"):
        import tempfile
        from hashlib import sha256
        from atelier_renderer import AtelierRenderer
        from render_worker import Ledger
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,{"AVC_RENDER_ROOT":root}):
          url="/api/jobs/"+source_jobs[0]+"/render"
          self.assertEqual(c.post(url,headers=other,json={}).status_code,404)
          self.assertEqual(c.post(url,headers=h,json={}).status_code,503)
          Path(root,"worker.ready").touch()
          self.assertTrue(c.get("/api/production/capabilities",headers=h).json()["taskRecovery"]["render"])
          submitted=c.post(url,headers=h,json={})
          self.assertEqual(submitted.status_code,202,submitted.text)
          rid=submitted.json()["id"]
          self.assertEqual(c.post(url,headers=h,json={}).json()["id"],rid)
          base="/api/renders/"+rid
          self.assertEqual(c.get(base+"/media",headers=h).status_code,404)
          adapter=AtelierRenderer(os.environ["AVC_TEST_RENDER_CHECKOUT"],os.environ["AVC_TEST_RENDER_ASSETS"],
                                   os.environ["AVC_TEST_RENDER_PYTHON"],os.environ["AVC_TEST_RENDER_NODE"])
          store=Ledger(root)
          self.assertEqual(store.run_one(adapter),"completed")
          self.assertEqual(c.get(base,headers=other).status_code,404)
          self.assertEqual(c.get(base+"/media",headers=other).status_code,404)
          status=c.get(base,headers=h).json()
          self.assertEqual(status["state"],"completed")
          self.assertGreater(status["frames"],0)
          media=c.get(base+"/media",headers=h)
          self.assertEqual(media.status_code,200)
          self.assertEqual(sha256(media.content).hexdigest(),status["digest"])
          self.assertEqual(len(media.content),status["bytes"])
          with store.open_result(str(uid),rid,"srt") as subs:
            srt=subs.read()
          for scene in episodes[0]["board"]["scenes"]:
            for shot in scene["shots"]:
              if shot["line"]:self.assertIn(shot["line"].encode(),srt)
          evidence=Path(os.environ["AVC_TEST_RENDER_EVIDENCE"])
          evidence.mkdir(parents=True,exist_ok=True)
          (evidence/"authenticated-fixture.mp4").write_bytes(media.content)
          (evidence/"authenticated-fixture.srt").write_bytes(srt)
          (evidence/"result.json").write_text(json.dumps({"frames":status["frames"],"bytes":status["bytes"],"digest":status["digest"],
            "providerTransport":"mock","voice":"kokoro","accountIsolation":"passed","source":"authenticated episode job"},indent=2))
          print("PASS: authenticated outline/episode job -> Kokoro -> Atelier -> verified owner-only MP4")
      with patch.dict(os.environ,{"AVC_DEVICE_RENDER":"1"}):
        url="/api/jobs/"+source_jobs[0]+"/device-render"
        self.assertEqual(c.post(url,headers=other,json={}).status_code,404)
        self.assertEqual(c.post(url,json={}).status_code,401)
        grant=c.post(url,headers=h,json={})
        self.assertEqual(grant.status_code,200,grant.text)
        ticket=grant.json()["ticket"]
        self.assertEqual(c.post("/api/device-render/redeem",headers={"Origin":"https://evil.invalid"},json={"ticket":ticket}).status_code,403)
        redeemed=c.post("/api/device-render/redeem",headers={"Origin":"https://137-131-243-114.sslip.io"},json={"ticket":ticket})
        self.assertEqual(redeemed.status_code,200,redeemed.text)
        self.assertEqual(redeemed.json()["board"],episodes[0]["board"])
        self.assertEqual(c.post("/api/device-render/redeem",json={"ticket":ticket}).status_code,401)
      manifest={"version":1,"category":"suspense","duration":45,"seed":5,"outline":o,"episodes":episodes}
      r=c.post("/api/production/series",headers=h,json={"manifest":manifest});self.assertEqual(r.status_code,201,r.text)
      saved=r.json();ident=saved["id"]
      self.assertEqual(c.get("/api/production/series/"+ident,headers=other).status_code,404)
      regenerated=job(c,h,{**req,"operation":"scene","outline":o,"episode":1,"board":episodes[1]["board"],"scene":0})["production"]
      self.assertEqual(regenerated["scenes"][1],episodes[1]["board"]["scenes"][1])
      self.assertEqual(c.get("/api/jobs/"+source_jobs["scene"],headers=other).status_code,404)
      self.assertTrue(any(str(j["id"])==source_jobs["scene"] and j.get("title") for j in c.get("/api/jobs",headers=h).json()))
      self.assertNotIn(source_jobs["scene"],c.get("/api/jobs",headers=other).text)
      episodes[1]["board"]=regenerated
      r=c.post("/api/production/series/"+ident,headers=h,json={"manifest":manifest,"revision":1});self.assertEqual(r.status_code,200,r.text)
      self.assertEqual(c.get("/api/production/series/"+ident,headers=h).json()["manifest"]["episodes"][0],saved["manifest"]["episodes"][0])
      self.assertEqual(c.post("/api/production/series/"+ident,headers=h,json={"manifest":manifest,"revision":1}).status_code,409)
      with psycopg.connect(ADMIN) as db:
        self.assertTrue(all(b"fixture-key-not-real" not in bytes(row[0]) for row in db.execute("SELECT secret FROM byok_provider_config")))
        db.execute("UPDATE account_sessions SET expires_at=now()-interval '1 second' WHERE account_id=%s",(uid,))
      self.assertEqual(c.get("/api/auth/status",headers=h).status_code,401)
      login=c.post("/api/auth/login",headers={"Origin":WEB},json={"username":"owner","password":PASS})
      new=headers(login.json()["token"],WEB)
      self.assertEqual(c.get("/api/production/series/"+ident,headers=new).status_code,200)
      self.assertEqual(c.post("/api/auth/logout",headers=new,json={}).status_code,200)
      self.assertEqual(c.get("/api/auth/status",headers=new).status_code,401)
    print("PASS: actual API, PostgreSQL, queue, migration, CORS, BYOK encryption, three episodes, isolation, expiration and logout. Provider HTTP fixtures only.")
