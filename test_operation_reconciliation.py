"""Focused PostgreSQL/HTTP recovery acceptance. Run against a fresh isolated CI database."""
import os
from pathlib import Path
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg
from fastapi.testclient import TestClient
from accounts import Accounts
import app as api

class Recovery(unittest.TestCase):
    def test_read_only_lookup_and_concurrent_retry(self):
        admin = os.environ["CANDIDATE_ADMIN"]
        runtime = os.environ["DATABASE_URL"]
        self.assertIn("@127.0.0.1:", admin)
        self.assertIn("@127.0.0.1:", runtime)
        self.assertTrue(admin.endswith("/ai_video_test?sslmode=disable"))
        self.assertTrue(runtime.endswith("/ai_video_test?sslmode=disable"))
        alice, bob = uuid.uuid4(), uuid.uuid4()
        with psycopg.connect(admin, autocommit=True) as db:
            for name in ("001_projects.sql","002_video_jobs.sql","003_ai_providers.sql","004_byok.sql","005_production.sql","006_google_oidc.sql","007_account_identity.sql","008_task_recovery.sql"):
                db.execute(Path(name).read_text())
            db.execute("CREATE ROLE candidate_runtime LOGIN NOSUPERUSER NOBYPASSRLS")
            from psycopg import sql
            from urllib.parse import urlparse
            db.execute(sql.SQL("ALTER ROLE candidate_runtime PASSWORD {}").format(sql.Literal(urlparse(runtime).password)))
            for table in api.AUTH_TABLES + api.TENANT_TABLES:
                db.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON {} TO candidate_runtime").format(sql.Identifier(table)))
            db.execute("GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO candidate_runtime")
            db.execute("INSERT INTO accounts(id,username,password_hash) VALUES(%s,'recovery-alice','fixture'),(%s,'recovery-bob','fixture')",(alice,bob))
        with TestClient(api.app) as client:
            with api.connect() as db:
                a = {"Authorization":"Bearer "+Accounts(api.connect).issue(db,alice)}
                b = {"Authorization":"Bearer "+Accounts(api.connect).issue(db,bob)}
            key = str(uuid.uuid4())
            url = "/api/jobs/by-idempotency/"+key
            self.assertEqual(client.get(url).status_code,401)
            self.assertEqual(client.get(url,headers=a).status_code,404)
            self.assertEqual(client.get(url,headers=b).status_code,404)
            payload={"provider":"assisted","storyboard":{"title":"Recovery","scenes":[{"lines":["A porta abriu."]},{"lines":["Ela entrou."]}]}}
            def counts():
                with psycopg.connect(admin) as db:
                    return tuple(db.execute("SELECT count(*) FROM "+name).fetchone()[0] for name in ("video_jobs","byok_calls"))
            initial=counts()
            for _ in range(3):
                self.assertEqual(client.get(url,headers=a).status_code,404)
            self.assertEqual(counts(),initial)
            # Do not start a second lifespan: share the running ASGI app.
            def post():
                c=TestClient(api.app)
                try:
                    return c.post("/api/jobs",headers={**a,"Idempotency-Key":key},json=payload)
                finally:
                    c.close()
            with ThreadPoolExecutor(max_workers=2) as pool:
                one,two = list(pool.map(lambda _:post(),range(2)))
            self.assertEqual(one.status_code,202,one.text)
            self.assertEqual(two.status_code,202,two.text)
            ident=one.json()["id"]
            self.assertEqual(two.json()["id"],ident)
            recovered=client.get(url,headers=a)
            self.assertEqual(recovered.status_code,200)
            self.assertEqual(recovered.json()["id"],ident)
            self.assertEqual(client.get(url,headers=b).status_code,404)
            for _ in range(100):
                state=client.get(url,headers=a).json()["status"]
                if state=="succeeded": break
                time.sleep(.05)
            self.assertEqual(state,"succeeded")
            self.assertEqual(counts(),(initial[0]+1,initial[1]))
            other=client.post("/api/jobs",headers={**b,"Idempotency-Key":key},json=payload)
            self.assertEqual(other.status_code,202,other.text)
            self.assertNotEqual(other.json()["id"],ident)
            self.assertEqual(client.get(url,headers=b).json()["id"],other.json()["id"])
            self.assertEqual(client.get(url,headers=a).json()["id"],ident)
            self.assertEqual(client.get("/api/jobs/by-idempotency/invalid",headers=a).status_code,422)
