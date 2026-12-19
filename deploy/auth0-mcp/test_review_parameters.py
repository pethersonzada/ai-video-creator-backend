import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import maintenance_v2 as v

class ParameterTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        trust=root/"trust";trust.mkdir()
        self.root=root
        self.plan={"unit":"fixed.service","expires":int(time.time())+600}
        self.run=Mock(return_value="inactive")
        self.scopes={"infra:read","infra:services"}
        self.params={"job_id":"b5d12956-1f2e-4970-a968-dcf2fb153172","profile":"economy-720"}
        self.request={"token":"fixture","kind":"review_prepare","operation":"job_generate","parameters":self.params}
        for obj,key,value in [(v,"CONTROL",root),(v,"TRUST",trust),(v,"plan",Mock(return_value=self.plan)),(v.release,"secure_read",lambda p,n:p.read_bytes())]:
            m=patch.object(obj,key,value);m.start();self.addCleanup(m.stop)

    def test_closed_schema(self):
        for bad in [{},{**self.params,"account_id":"other"},{**self.params,"profile":"cinema-1080"},{**self.params,"job_id":"../../etc"},{**self.params,"job_id":True},[self.params]]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                v.validate_parameters("job_generate",bad)
        with self.assertRaises(ValueError):v.validate_parameters("worker_start",{"command":"ls"})
        with self.assertRaises(ValueError):v.validate_parameters("publish_android",{"artifact_sha256":"a"*64,"version_code":True})

    def test_ticket_binds_exact_parameters(self):
        ticket=v.reviewed(self.request,self.scopes,self.run)
        self.assertEqual(ticket["parameters"],self.params)
        self.assertFalse(v.approved_path("job_generate").exists())
        execute={"token":"fixture","kind":"review_execute","operation":"job_generate","confirmation":ticket["confirmation"]}
        with self.assertRaises(ValueError):
            v.reviewed({**execute,"parameters":{**self.params,"profile":"cinema-720"}},self.scopes,self.run)
        self.assertTrue(v.reviewed(execute,self.scopes,self.run)["accepted"])
        self.assertEqual(v.consume_parameters("job_generate",self.run),self.params)
        with self.assertRaises(FileNotFoundError):v.consume_parameters("job_generate",self.run)

    def test_tampered_plan_and_expired_approval(self):
        t=v.reviewed(self.request,self.scopes,self.run)
        e={"token":"fixture","kind":"review_execute","operation":"job_generate","confirmation":t["confirmation"]}
        with patch.object(v,"plan",return_value={**self.plan,"unit":"other.service"}),self.assertRaises(ValueError):
            v.reviewed(e,self.scopes,self.run)
        v.reviewed(e,self.scopes,self.run)
        p=v.approved_path("job_generate")
        record=json.loads(p.read_text());record["expires"]=0;p.write_text(json.dumps(record))
        with self.assertRaises(ValueError):v.consume_parameters("job_generate",self.run)

    def test_service_failure_removes_staged_approval(self):
        t=v.reviewed(self.request,self.scopes,self.run)
        def fail(*args):
            if args[1]=="start":raise RuntimeError("fixture")
            return "inactive"
        self.run.side_effect=fail
        with self.assertRaises(RuntimeError):
            v.reviewed({"token":"fixture","kind":"review_execute","operation":"job_generate","confirmation":t["confirmation"]},self.scopes,self.run)
        self.assertFalse(v.approved_path("job_generate").exists())

if __name__=="__main__":unittest.main()

class CrashApprovalTests(ParameterTests):
    def test_boot_change_blocks_replay(self):
        t=v.reviewed(self.request,self.scopes,self.run)
        e={"token":"fixture","kind":"review_execute","operation":"job_generate","confirmation":t["confirmation"]}
        with patch.object(v,"boot_id",return_value="new-boot"),self.assertRaises(ValueError):
            v.reviewed(e,self.scopes,self.run)
        v.reviewed(e,self.scopes,self.run)
        with patch.object(v,"boot_id",return_value="new-boot"),self.assertRaises(ValueError):
            v.consume_parameters("job_generate",self.run)

    def test_interrupted_dispatch_cannot_reuse_ticket(self):
        t=v.reviewed(self.request,self.scopes,self.run)
        e={"token":"fixture","kind":"review_execute","operation":"job_generate","confirmation":t["confirmation"]}
        with patch.object(v,"stage_parameters",side_effect=InterruptedError),self.assertRaises(InterruptedError):
            v.reviewed(e,self.scopes,self.run)
        with self.assertRaises(FileNotFoundError):
            v.reviewed(e,self.scopes,self.run)
