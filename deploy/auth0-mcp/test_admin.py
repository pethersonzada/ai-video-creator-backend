import os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
os.environ["AVC_MCP_TEST"]="1"
os.environ["AVC_AUTH0_CLIENT_ID"]="fixture_client_id_123456789"
os.environ["AVC_AUTH0_OWNER_SUB"]="auth0|fixture_owner_12345678"
import admin_tools as a
import broker as b
from patch_caddy import patch as caddy_patch
class AdminTest(unittest.TestCase):
    def test_isolated_workspace_and_hash(self):
        with tempfile.TemporaryDirectory() as td:
            state=Path(td)
            out=a.file_write_at(state,"draft.py","pass\n","NEW")
            self.assertEqual(a.file_read_at(state,"draft.py")["sha256"],out["sha256"])
            with self.assertRaises(ValueError):a.file_write_at(state,"draft.py","x","NEW")
            with self.assertRaises(ValueError):a.file_write_at(state,"../app.py","x","NEW")
            with self.assertRaises(ValueError):a.file_write_at(state,".env","x","NEW")
            (state/"workspace"/"linked.txt").symlink_to("/etc/passwd")
            with self.assertRaises(ValueError):a.file_read_at(state,"linked.txt")
            self.assertFalse(out["live_code_modified"])
    def test_broker_rejects_unapproved_scope_and_command(self):
        with patch.object(b,"authenticate",return_value={"infra:read"}),patch.object(b,"run") as run:
            for req in ({"token":"fixture","kind":"read","operation":"queue_status"},{"token":"fixture","kind":"execute","operation":"deploy_backend"},{"token":"fixture","kind":"read","operation":"shell"}):
                with self.assertRaises(ValueError):b.handle(req)
            run.assert_not_called()
    def test_confirmation_one_use_and_exact_operation(self):
        with tempfile.TemporaryDirectory() as td,patch.object(b,"STATE",Path(td)),patch.object(b,"run",return_value="") as run:
            t=b.ticket("prepare","deploy_backend")
            with self.assertRaises(ValueError):b.ticket("execute","create_backup",t["confirmation"])
            with self.assertRaises(ValueError):b.ticket("execute","deploy_backend","wrong")
            self.assertTrue(b.ticket("execute","deploy_backend",t["confirmation"])["accepted"])
            with self.assertRaises(ValueError):b.ticket("execute","deploy_backend",t["confirmation"])
            run.assert_called_once_with("/usr/bin/systemctl","start","--no-block","avc-admin-deploy.service")
    def test_expired_confirmation(self):
        with tempfile.TemporaryDirectory() as td,patch.object(b,"STATE",Path(td)),patch.object(b,"run") as run:
            with patch.object(b.time,"time",return_value=1000):t=b.ticket("prepare","restart_service")
            with patch.object(b.time,"time",return_value=1301):
                with self.assertRaises(ValueError):b.ticket("execute","restart_service",t["confirmation"])
            run.assert_not_called()
    def test_caddy_only_target_and_conflict(self):
        original="137-131-243-114.sslip.io {\n handle { respond 404 }\n}\n"
        edited=caddy_patch(original)
        self.assertIn("reverse_proxy 127.0.0.1:8093",edited)
        self.assertIn("handle { respond 404 }",edited)
        with self.assertRaises(ValueError):caddy_patch(edited)
        with self.assertRaises(ValueError):caddy_patch("other.invalid { }")
if __name__=="__main__":unittest.main(verbosity=2)
