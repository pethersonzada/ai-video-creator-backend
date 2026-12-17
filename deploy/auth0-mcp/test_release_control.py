import json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
import release_control as r

class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.p=json.loads((Path(__file__).with_name("backend-release.json")).read_text())
    def test_manifest_restricts_paths_and_revision(self):
        r.validate_plan(self.p)
        self.p["files"]["../../etc/passwd"]=self.p["files"].pop("ai_multi.py")
        with self.assertRaises(RuntimeError):r.validate_plan(self.p)
    def test_no_unreviewed_fields(self):
        self.p["url"]="https://example.invalid"
        with self.assertRaises(RuntimeError):r.validate_plan(self.p)
    def test_changed_plan_cannot_reuse_approval(self):
        with tempfile.TemporaryDirectory() as td,patch.object(r,"plan",return_value=(self.p,"one")):
            state=Path(td)
            r.stage_approval(state,"deploy_backend","one")
            with patch.object(r,"secure_read",side_effect=lambda p,limit=16000:p.read_bytes()):
                with patch.object(r,"plan",return_value=(self.p,"two")):
                    with self.assertRaises(RuntimeError):r.consume(state,"deploy_backend")
                self.assertEqual(r.consume(state,"deploy_backend"),(self.p,"one"))
                self.assertFalse(r.approval_path(state,"deploy_backend").exists())
    def test_mismatch_cannot_download_or_install(self):
        bad={n:b"wrong" for n in r.ALLOWED}
        with tempfile.TemporaryDirectory() as td,patch.object(r,"current_dir",return_value=Path(td)),patch.object(r,"snapshot",return_value=bad),patch.object(r,"fetch_sources") as fetch:
            with self.assertRaisesRegex(RuntimeError,"baseline"):r.apply(self.p,"one","deploy_backend")
            fetch.assert_not_called()
    def test_ci_provenance_requires_exact_head(self):
        wrong={"head_sha":"0"*40,"head_branch":self.p["branch"],"head_repository":{"full_name":r.REPO},"status":"completed","conclusion":"success","path":".github/workflows/compact-episode.yml"}
        with patch.object(r,"get",return_value=json.dumps(wrong).encode()):
            with self.assertRaises(RuntimeError):r.verify_ci(self.p)
    def test_selection_rejects_changed_baseline(self):
        import release_selection as s
        with tempfile.TemporaryDirectory() as td,patch.object(s,"check_baseline",side_effect=RuntimeError("baseline")):
            with self.assertRaises(RuntimeError):s.prepare(Path(td),json.dumps(self.p))
            self.assertFalse((Path(td)/"pending-selection.json").exists())
    def test_selection_confirmation_bound_to_manifest(self):
        import release_selection as s
        with tempfile.TemporaryDirectory() as td,patch.object(s,"check_baseline"),patch.object(r,"plan",return_value=(self.p,"previous")):
            state=Path(td)
            out=s.prepare(state,json.dumps(self.p))
            self.assertEqual(out["plan_sha256"],r.digest(s.canonical(self.p)))
            self.assertFalse((state/"selected-release.json").exists())
            self.assertTrue(out["requires_explicit_owner_approval"])
    def test_wrong_blob_is_not_compiled(self):
        with patch.object(r,"get",return_value=b"pass\n"):
            with self.assertRaisesRegex(RuntimeError,"CI guard source mismatch|Pinned source"):r.fetch_sources(self.p)
if __name__=="__main__":unittest.main()
