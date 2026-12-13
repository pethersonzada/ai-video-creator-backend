import os, uuid, unittest, json
import psycopg
from psycopg.types.json import Jsonb
from pathlib import Path
from production import Manifest
from test_production import outline
from test_cinema_direction import sample

class RLS(unittest.TestCase):
    def test_series_rls_and_revision(self):
        url=os.environ["PRODUCTION_TEST_ADMIN"]
        alice,bob,ident=uuid.uuid4(),uuid.uuid4(),uuid.uuid4()
        with psycopg.connect(url,autocommit=True) as db:
            for path in ("001_projects.sql","002_video_jobs.sql","003_ai_providers.sql","004_byok.sql","005_production.sql","006_google_oidc.sql","007_account_identity.sql"):
                db.execute(Path(path).read_text())
            db.execute("CREATE ROLE production_runtime LOGIN PASSWORD 'test-runtime' NOSUPERUSER NOBYPASSRLS")
            db.execute("GRANT SELECT,INSERT,UPDATE ON production_series,production_ideas TO production_runtime")
            db.execute("GRANT SELECT,INSERT,UPDATE,DELETE ON accounts,account_sessions,account_invites,auth_attempts,external_identities,oauth_transactions,oauth_enrollments TO production_runtime")
            db.execute("INSERT INTO accounts(id,username,password_hash) VALUES(%s,'alice-test','fixture'),(%s,'bob-test','fixture')",(alice,bob))
        raw=dict(version=1,category="suspense",duration=45,seed=5,outline=outline(),episodes=[dict(id="episode-1",plan=outline()["episodes"][0],board=sample(),approved=True)])
        manifest=Manifest.model_validate(raw).model_dump(exclude_none=True)
        url=os.environ["PRODUCTION_TEST_RUNTIME"]
        with psycopg.connect(url) as db:
            db.execute("SELECT set_config('app.account_id',%s,true)",(str(alice),))
            db.execute("INSERT INTO production_series(id,manifest) VALUES(%s,%s)",(ident,Jsonb(manifest)))
            db.execute("INSERT INTO production_ideas(id,category,idea) VALUES(%s,'suspense',%s)",(ident,Jsonb({'title':'private'})))
        with psycopg.connect(url) as db:
            db.execute("SELECT set_config('app.account_id',%s,true)",(str(bob),))
            self.assertIsNone(db.execute("SELECT manifest FROM production_series WHERE id=%s",(ident,)).fetchone())
            self.assertIsNone(db.execute("SELECT idea FROM production_ideas WHERE id=%s",(ident,)).fetchone())
            self.assertEqual(db.execute("UPDATE production_series SET revision=2 WHERE id=%s",(ident,)).rowcount,0)
        with psycopg.connect(url) as db:
            db.execute("SELECT set_config('app.account_id',%s,true)",(str(alice),))
            self.assertEqual(db.execute("SELECT revision FROM production_series WHERE id=%s",(ident,)).fetchone()[0],1)
            self.assertEqual(db.execute("UPDATE production_series SET revision=2 WHERE id=%s AND revision=1",(ident,)).rowcount,1)
            self.assertEqual(db.execute("UPDATE production_series SET revision=3 WHERE id=%s AND revision=1",(ident,)).rowcount,0)

        # Test OIDC state, browser proof and one-time exchange with the real database.
        from accounts import Accounts, HASH
        from google_oidc import Google, Link, Start, Finish, REDIRECT
        from contextlib import contextmanager
        from unittest.mock import patch
        from fastapi import HTTPException
        import secrets
        from urllib.parse import urlparse,parse_qs
        @contextmanager
        def connect():
            with psycopg.connect(url) as db:yield db
        password="isolated-test-password"
        with connect() as db:
            db.execute("UPDATE accounts SET password_hash=%s WHERE id=%s",(HASH.hash(password),alice))
            token=Accounts(connect).issue(db,alice)
        user=Accounts(connect).authenticate("Bearer "+token)
        with patch.dict(os.environ,{"GOOGLE_CLIENT_ID":"fixture.apps.googleusercontent.com","GOOGLE_CLIENT_SECRET":"fixture-secret","GOOGLE_REDIRECT_URI":REDIRECT}):
            g=Google(connect)
            proof=secrets.token_hex(32)
            tx=g.start(Link(browser=proof,password=password),user)
            params=parse_qs(urlparse(tx["url"]).query)
            self.assertEqual(params["code_challenge_method"],["S256"])
            self.assertTrue(params["nonce"][0])
            with patch("google_oidc.exchange",return_value=("test-sub","alice@example.test","Alice","")) as exchange:
                with self.assertRaises(HTTPException):g.finish(Finish(browser=secrets.token_hex(32),state=tx["state"],code="fixture"))
                exchange.assert_not_called()
                result=g.finish(Finish(browser=proof,state=tx["state"],code="fixture"))
                exchange.assert_called_once()
                self.assertEqual(Accounts(connect).authenticate("Bearer "+result["token"])["id"],alice)
                with self.assertRaises(HTTPException):Accounts(connect).authenticate("Bearer "+token)
                with self.assertRaises(HTTPException):g.finish(Finish(browser=proof,state=tx["state"],code="fixture"))
                self.assertTrue(g.profile(Accounts(connect).authenticate("Bearer "+result["token"]))["linked"])
