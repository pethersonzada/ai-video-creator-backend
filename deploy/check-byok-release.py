import os,sys,importlib.util
from pathlib import Path
import psycopg
from fastapi.testclient import TestClient
admin=os.environ["DATABASE_URL"]
runtime="postgresql://ai-video:test-runtime@127.0.0.1:5432/ai_video_test?sslmode=disable"
token="rollback-test-only-not-production-"+"x"*32
board={"scenes":[{"narration":"Existing project"}]}
def sql(s,args=None):
    with psycopg.connect(admin,autocommit=True) as db:return db.execute(s,args)
with psycopg.connect(admin,autocommit=True) as db:
    db.execute(Path("001_projects.sql").read_text())
    db.execute("CREATE ROLE \"ai-video\" LOGIN PASSWORD 'test-runtime' NOSUPERUSER NOBYPASSRLS")
    db.execute('GRANT SELECT,INSERT ON projects TO "ai-video"; GRANT USAGE ON SEQUENCE projects_id_seq TO "ai-video";')
os.environ.update(DATABASE_URL=runtime,OWNER_TOKEN=token)
spec=importlib.util.spec_from_file_location("legacy_backend","/tmp/legacy-app.py")
legacy=importlib.util.module_from_spec(spec);spec.loader.exec_module(legacy)
headers={"Authorization":"Bearer "+token}
def client():
    return TestClient(legacy.app)
with client() as c:
    r=c.post("/api/projects",headers=headers,json={"title":"Legacy preserved","storyboard":board})
    assert r.status_code==201,r.text
    pid=r.json()["id"]
with psycopg.connect(admin,autocommit=True) as db:
    for p in ("002_video_jobs.sql","003_ai_providers.sql","004_byok.sql"):db.execute(Path(p).read_text())
    db.execute('GRANT UPDATE ON projects TO "ai-video"')
with client() as c:
    assert c.get("/api/projects",headers=headers).json()==[]
    assert c.get(f"/api/projects/{pid}",headers=headers).status_code==404
    assert c.post("/api/projects",headers=headers,json={"title":"Must fail","storyboard":board}).status_code==503
print("PASS: legacy backend cannot access or insert projects while migrated RLS is active")
with psycopg.connect(admin,autocommit=True) as db:
    db.execute(Path("deploy/byok-rollback.sql").read_text())
    assert db.execute("SELECT count(*) FROM projects").fetchone()[0]==1
    assert db.execute("SELECT to_regclass('accounts') IS NULL AND to_regclass('video_jobs') IS NULL AND to_regclass('byok_provider_config') IS NULL").fetchone()[0]
    assert not db.execute("SELECT relrowsecurity FROM pg_class WHERE oid='projects'::regclass").fetchone()[0]
with client() as c:
    assert c.get("/ready").status_code==200
    assert c.get("/api/projects").status_code==401
    assert c.get(f"/api/projects/{pid}",headers=headers).json()["storyboard"]==board
    assert c.post("/api/projects",headers=headers,json={"title":"After rollback","storyboard":board}).status_code==201
print("PASS: exact old FastAPI backend authenticates, reads preserved project and writes after rollback")
with psycopg.connect(admin,autocommit=True) as db:
    for p in ("002_video_jobs.sql","003_ai_providers.sql","004_byok.sql"):db.execute(Path(p).read_text())
    assert db.execute("SELECT count(*) FROM projects").fetchone()[0]==2
print("PASS: migration can be applied again without losing projects")
