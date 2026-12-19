import tempfile
import unittest
from pathlib import Path
import complement_roles as r

class RolesTest(unittest.TestCase):
    def manifest(self):
        return {name:"a"*64 for role in r.REQUIRED_ROLES for name in r.asset_names(role)}
    def test_full_required_set(self):
        self.assertEqual(set(r.validate_complete(self.manifest())),r.REQUIRED_ROLES)
        with self.assertRaises(ValueError):r.validate_complete(self.manifest(),{"restore_rehearsal"})
    def test_missing_any_role_refused(self):
        for name in self.manifest():
            hashes=self.manifest();del hashes[name]
            with self.subTest(name=name),self.assertRaises(ValueError):r.validate_complete(hashes)
    def test_not_an_arbitrary_systemd_unit(self):
        for bad in ("ssh","../../escape","restore_production","firewall_apply"):
            with self.assertRaises(ValueError):r.unit_name(bad)
    def test_command_fixed(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/r.unit_name("worker_start")
            p.write_text("[Service]\nType=oneshot\nExecStart=/usr/bin/python3 -I /etc/avc-auth0-mcp/reviewed/worker_start.payload\n")
            r.verify_unit("worker_start",d)
            p.write_text(p.read_text()+"ExecStart=/bin/sh\n")
            with self.assertRaises(ValueError):r.verify_unit("worker_start",d)
    def test_manifest_identity(self):
        m=r.manifest("worker_start","b"*40,self.manifest(),123)
        self.assertEqual(m["role"],"worker_start")
        self.assertEqual(m["artifact_sha256"],"a"*64)

if __name__=="__main__":unittest.main()
