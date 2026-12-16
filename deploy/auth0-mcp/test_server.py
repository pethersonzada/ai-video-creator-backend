import os,time,unittest,tempfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient
os.environ["AVC_MCP_TEST"]="1"
os.environ["AVC_AUTH0_CLIENT_ID"]="fixture_client_id_123456789"
os.environ["AVC_AUTH0_OWNER_SUB"]="auth0|fixture_owner_12345678"
import server

class TestAuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        cls.client=TestClient(server.app,base_url="http://127.0.0.1:8093")
        cls.client.__enter__()
    @classmethod
    def tearDownClass(cls):cls.client.__exit__(None,None,None)
    def token(self,**changes):
        now=int(time.time())
        d={"iss":server.ISSUER,"aud":[server.RESOURCE,server.ISSUER+"userinfo"],"sub":server.OWNER,
           "azp":server.CLIENT,"iat":now,"exp":now+300,"scope":"infra:read infra:files"}
        d.update(changes)
        return jwt.encode(d,self.key,algorithm="RS256",headers={"kid":"fixture","typ":"JWT"})
    def test_valid(self):
        self.assertIn(server.PROBE,server.verify_claims(self.token(),self.key.public_key()))
    def test_invalid_claims(self):
        for d in ({"sub":"auth0|other"},{"aud":"https://other.invalid"},{"aud":[server.RESOURCE,"https://other.invalid"]},{"iss":"https://other.invalid"},{"azp":"other"},{"client_id":"other"},{"scope":"infra:files"},{"exp":1},{"gty":"client-credentials"}):
            with self.subTest(d=d),self.assertRaises(Exception):server.verify_claims(self.token(**d),self.key.public_key())
    def test_signature(self):
        with self.assertRaises(jwt.InvalidSignatureError):
            server.verify_claims(self.token(),rsa.generate_private_key(public_exponent=65537,key_size=2048).public_key())
    def test_discovery(self):
        c=self.client
        self.assertEqual(c.get(server.META).json()["resource"],server.RESOURCE)
        self.assertEqual(c.get("/infra/mcp").status_code,401)
        self.assertEqual(c.get("/infra/mcp",headers={"Origin":"https://other.invalid"}).status_code,403)
        self.assertEqual(c.post("/infra/mcp",headers={"Authorization":"Bearer invalid"},json={}).status_code,401)
    def test_protocol_and_actual_file_probe_in_fixture_directory(self):
        c=self.client;h={"Authorization":"Bearer "+self.token(),"Accept":"application/json, text/event-stream"}
        with patch.object(server.JWKS,"get_signing_key_from_jwt",return_value=SimpleNamespace(key=self.key.public_key())),tempfile.TemporaryDirectory() as td,patch.object(server,"STATE",Path(td)):
            init=c.post("/infra/mcp",headers=h,json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"fixture","version":"1"}}})
            self.assertEqual(init.status_code,200,init.text)
            tools=c.post("/infra/mcp",headers=h,json={"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}})
            self.assertEqual({t["name"] for t in tools.json()["result"]["tools"]},set(server.TOOLS)|set(server.admin_tools.TOOL_NAMES)|set(server.update_tools.TOOL_NAMES))
            for descriptor in tools.json()["result"]["tools"]:
                for scheme in descriptor["_meta"]["securitySchemes"]:
                    scopes=scheme["scopes"]
                    self.assertEqual(len(scopes),len(set(scopes)),descriptor["name"])
            for name in ("ping","server_status","write_probe"):
                res=c.post("/infra/mcp",headers=h,json={"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":name,"arguments":{}}})
                self.assertEqual(res.status_code,200,res.text)
                self.assertFalse(res.json()["result"].get("isError",False),res.text)
            self.assertTrue((Path(td)/"write-probe.json").is_file())
            h["Authorization"]="Bearer "+self.token(scope="infra:read")
            denied=c.post("/infra/mcp",headers=h,json={"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"write_probe","arguments":{}}})
            self.assertEqual(denied.status_code,403)

if __name__=="__main__":unittest.main(verbosity=2)
