import os,unittest,uuid,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import psycopg
from fastapi.testclient import TestClient
from accounts import Accounts
from psycopg.types.json import Jsonb
import app as api

class APK34QueueTest(unittest.TestCase):
    def test_sql_expiration_and_regeneration(self):
        admin=os.environ["CANDIDATE_ADMIN"]; runtime=os.environ["DATABASE_URL"]
        assert admin.endswith("/ai_video_test?sslmode=disable") and runtime.endswith("/ai_video_test?sslmode=disable")
        a,b=uuid.uuid4(),uuid.uuid4()
        with psycopg.connect(admin,autocommit=True) as db:
            for name in ("001_projects.sql","002_video_jobs.sql","003_ai_providers.sql","004_byok.sql","005_production.sql","006_google_oidc.sql","007_account_identity.sql","008_task_recovery.sql"):db.execute(Path(name).read_text())
            db.execute("CREATE ROLE candidate_runtime LOGIN PASSWORD 'test-runtime' NOSUPERUSER NOBYPASSRLS")
            from psycopg import sql
            for table in api.AUTH_TABLES+api.TENANT_TABLES:db.execute(sql.SQL("GRANT SELECT,INSERT,UPDATE,DELETE ON {} TO candidate_runtime").format(sql.Identifier(table)))
            db.execute("GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO candidate_runtime")
            db.execute("INSERT INTO accounts(id,username,password_hash) VALUES(%s,'apk34-a','fixture'),(%s,'apk34-b','fixture')",(a,b))
        with TestClient(api.app) as client:
            # Stop the isolated worker to test transitions deterministically; no provider network.
            api.queue.close()
            api.queue.stop.clear()
            with api.connect() as db:
                h={"Authorization":"Bearer "+Accounts(api.connect).issue(db,a)}
                other={"Authorization":"Bearer "+Accounts(api.connect).issue(db,b)}
            prompt="Ideia original. "+"x"*2984
            request={"operation":"outline","category":"suspense","theme":prompt}
            posted=client.post("/api/production/jobs",headers=h,json=request)
            self.assertEqual(posted.status_code,202,posted.text)
            ident=uuid.UUID(posted.json()["id"])
            with psycopg.connect(admin) as db:
                self.assertEqual(db.execute("SELECT request->'production'->>'theme' FROM video_jobs WHERE id=%s",(ident,)).fetchone()[0],prompt)
            row=api.queue.claim();self.assertEqual(row[0],ident)
            api.queue.finish(ident,"succeeded",{"production":{"title":"Original"}},attempt=row[-1])
            self.assertEqual(client.get("/api/jobs/"+str(ident),headers=h).json()["result"],{"production":{"title":"Original"}})
            self.assertEqual(client.post("/api/jobs/"+str(ident)+"/regenerate",headers=h).status_code,409)
            # An already completed job is immutable under repeated cancellation.
            terminal=client.get("/api/jobs/"+str(ident),headers=h).json()
            self.assertEqual(client.post("/api/jobs/"+str(ident)+"/cancel",headers=other).status_code,404)
            repeated=client.post("/api/jobs/"+str(ident)+"/cancel",headers=h)
            self.assertEqual(repeated.status_code,200,repeated.text)
            self.assertEqual(repeated.json()["updatedAt"],terminal["updatedAt"])
            self.assertEqual(client.get("/api/jobs/"+str(ident),headers=h).json(),terminal)

            # First cancellation transitions running -> cancel_requested. A
            # retry must not extend the watchdog's deadline or allow late success.
            cancelling=uuid.UUID(client.post("/api/production/jobs",headers=h,json=request).json()["id"])
            active=api.queue.claim();self.assertEqual(active[0],cancelling)
            cancel_url="/api/jobs/"+str(cancelling)+"/cancel"
            first=client.post(cancel_url,headers=h)
            self.assertEqual(first.status_code,200,first.text)
            self.assertEqual(first.json()["status"],"cancel_requested")
            with psycopg.connect(admin) as db:
                db.execute("UPDATE video_jobs SET updated_at=now()-interval '7 minutes' WHERE id=%s",(cancelling,))
            aged=client.get("/api/jobs/"+str(cancelling),headers=h).json()
            self.assertEqual(client.post(cancel_url,headers=other).status_code,404)
            with ThreadPoolExecutor(max_workers=2) as pool:
                retries=list(pool.map(lambda _:client.post(cancel_url,headers=h),range(2)))
            for retry in retries:
                self.assertEqual(retry.status_code,200,retry.text)
                self.assertEqual(retry.json()["status"],"cancel_requested")
                self.assertEqual(retry.json()["updatedAt"],aged["updatedAt"])
            api.queue.expire()
            api.queue.finish(cancelling,"succeeded",{"wrong":True},attempt=active[-1])
            cancelled=client.get("/api/jobs/"+str(cancelling),headers=h).json()
            self.assertEqual(cancelled["status"],"cancelled")
            self.assertIsNone(cancelled["result"])
            self.assertEqual(client.post(cancel_url,headers=h).json()["updatedAt"],cancelled["updatedAt"])

            queued=uuid.UUID(client.post("/api/production/jobs",headers=h,json=request).json()["id"])
            queued_url="/api/jobs/"+str(queued)+"/cancel"
            gone=client.post(queued_url,headers=h)
            self.assertEqual(gone.status_code,200,gone.text)
            self.assertEqual(gone.json()["status"],"cancelled")
            self.assertEqual(client.post(queued_url,headers=h).json()["updatedAt"],gone.json()["updatedAt"])
            self.assertIsNone(api.queue.claim())

            failed=uuid.UUID(client.post("/api/production/jobs",headers=h,json=request).json()["id"])
            row=api.queue.claim();self.assertEqual(row[0],failed)
            with psycopg.connect(admin) as db:db.execute("UPDATE video_jobs SET updated_at=now()-interval '7 minutes' WHERE id=%s",(failed,))
            api.queue.expire()
            self.assertEqual(client.get("/api/jobs/"+str(failed),headers=h).json()["errorCode"],"job_deadline")
            api.queue.finish(failed,"succeeded",{"wrong":True},attempt=row[-1])
            self.assertEqual(client.get("/api/jobs/"+str(failed),headers=h).json()["status"],"failed")
            url="/api/jobs/"+str(failed)+"/regenerate"
            self.assertEqual(client.post(url,headers=other).status_code,404)
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses=list(pool.map(lambda _:client.post(url,headers=h),range(2)))
            self.assertEqual([r.status_code for r in responses],[202,202])
            new=responses[0].json()["id"]
            self.assertEqual(new,responses[1].json()["id"])
            self.assertNotEqual(new,str(failed))
            self.assertEqual(client.post("/api/jobs/"+str(failed)+"/resume",headers={**h,"Idempotency-Key":str(uuid.uuid4())},json={}).status_code,409)
            with psycopg.connect(admin) as db:
                self.assertEqual(db.execute("SELECT request FROM video_jobs WHERE id=%s",(new,)).fetchone()[0],db.execute("SELECT request FROM video_jobs WHERE id=%s",(failed,)).fetchone()[0])
            self.assertEqual(client.get("/api/jobs/"+str(ident),headers=h).json()["status"],"succeeded")
