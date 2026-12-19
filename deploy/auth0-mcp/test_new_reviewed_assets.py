import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from test_reviewed_payloads import module
import maintenance_v2 as v

class Assets(unittest.TestCase):
    def test_five_schema(self):
        for role in ("worker_release","worker_revert"):
            good={"revision":"a"*40,"manifest_sha256":"b"*64}
            self.assertEqual(v.validate_parameters(role,good),good)
            with self.assertRaises(ValueError):v.validate_parameters(role,{**good,"path":"/etc"})
        for role in ("project_apply","project_restore"):
            good={"before_sha256":"a"*64,"after_sha256":"b"*64}
            self.assertEqual(v.validate_parameters(role,good),good)
            with self.assertRaises(ValueError):v.validate_parameters(role,{**good,"after_sha256":"a"*64})
        self.assertEqual(v.validate_parameters("migration",{"migration_id":"008_task_recovery"}),{"migration_id":"008_task_recovery"})
        with self.assertRaises(ValueError):v.validate_parameters("migration",{"migration_id":"DROP TABLE"})
    def test_policy_backup_and_restore(self):
        m=module("project_apply")
        with tempfile.TemporaryDirectory() as t:
            r=Path(t);(r/"history").mkdir();(r/"incoming").mkdir()
            old=b'{"profiles":["economy-720"]}';new=b'{"profiles":["cinema-720"]}'
            a,b=map(m.digest,(old,new))
            (r/"render-policy.json").write_bytes(old)
            (r/"incoming"/(b+".json")).write_bytes(new)
            with patch.object(m,"PROJECT",r),patch.object(m,"directory"),patch.object(m,"read",lambda p,limit:p.read_bytes()):
                m.project("project_apply",{"before_sha256":a,"after_sha256":b})
                self.assertEqual((r/"render-policy.json").read_bytes(),new)
                self.assertEqual((r/"history"/(a+".json")).read_bytes(),old)
                with self.assertRaises(RuntimeError): m.project("project_apply",{"before_sha256":a,"after_sha256":b})
                m.project("project_restore",{"before_sha256":b,"after_sha256":a})
                self.assertEqual((r/"render-policy.json").read_bytes(),old)
    def test_policy_rejects_executable_or_unknown(self):
        m=module("project_apply")
        for bad in (b'{"profiles":["economy-720"],"command":"sh"}',b'{"profiles":[]}',b'{"profiles":["invalid"]}'):
            with self.assertRaises(RuntimeError):m.policy(bad)
    def test_revision_switch_and_revert(self):
        m=module("worker_release")
        with tempfile.TemporaryDirectory() as t:
            r=Path(t)
            a={"revision":"a"*40,"manifest_sha256":"b"*64}
            b={"revision":"c"*40,"manifest_sha256":"d"*64}
            (r/"selection.json").write_text(json.dumps({"current":a,"previous":None}))
            with patch.object(m,"WORKER",r),patch.object(m,"directory"),patch.object(m,"read",lambda p:p.read_bytes()),patch.object(m,"worker_revision"),patch.object(m,"run",return_value="inactive"):
                m.switch_worker("worker_release",b)
                self.assertEqual(json.loads((r/"selection.json").read_text()),{"current":b,"previous":a})
                m.switch_worker("worker_revert",a)
                self.assertEqual(json.loads((r/"selection.json").read_text()),{"current":a,"previous":b})
                with self.assertRaises(RuntimeError):m.switch_worker("worker_revert",a)
    def test_worker_backend_contract(self):
        m=module("job_generate")
        with tempfile.TemporaryDirectory() as t:
            base=Path(t);current=base/"current";current.mkdir()
            revision="a"*40
            release=base/"releases"/revision;release.mkdir(parents=True)
            files={}
            for name in ("render_worker.py","cinema_direction.py","render_media.py"):
                raw=name.encode();(current/name).write_bytes(raw)
                files["backend/"+name]=hashlib.sha256(raw).hexdigest()
            raw=json.dumps({"revision":revision,"files":files}).encode()
            (release/"review.json").write_bytes(raw)
            (base/"selection.json").write_text(json.dumps({"current":{"revision":revision,"manifest_sha256":hashlib.sha256(raw).hexdigest()}}))
            reader=lambda p,limit:p.read_bytes()
            m.verify_compatibility(current,reader,base)
            (current/"cinema_direction.py").write_text("changed")
            with self.assertRaises(ValueError):m.verify_compatibility(current,reader,base)
    def test_migration_fixed_atomic_checksum(self):
        m=module("migration")
        self.assertTrue(m.MIGRATION.startswith("BEGIN;"))
        self.assertTrue(m.MIGRATION.rstrip().endswith("COMMIT;"))
        self.assertIn("pg_advisory_xact_lock",m.MIGRATION)
        self.assertIn("schema_migrations",m.MIGRATION)
        self.assertIn("migration checksum mismatch",m.MIGRATION)
        self.assertIn("DO $avc$ BEGIN",m.MIGRATION)
        self.assertIn("END $avc$;",m.MIGRATION)

if __name__=="__main__":unittest.main()
