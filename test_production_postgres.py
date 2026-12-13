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
            for path in ("001_projects.sql","002_video_jobs.sql","003_ai_providers.sql","004_byok.sql","005_production.sql"):
                db.execute(Path(path).read_text())
            db.execute("CREATE ROLE production_runtime LOGIN PASSWORD 'test-runtime' NOSUPERUSER NOBYPASSRLS")
            db.execute("GRANT SELECT,INSERT,UPDATE ON production_series,production_ideas TO production_runtime")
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
