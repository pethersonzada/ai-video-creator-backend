import time, unittest
from unittest.mock import patch
from types import SimpleNamespace
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient
import server

class Security(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        cls.client=TestClient(server.app,base_url="http://127.0.0.1:8093")
        cls.client.__enter__()
    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None,None,None)
    def token(self,**updates):
        now=int(time.time())
        data={"iss":server.ISSUER,"aud":server.RESOURCE,"sub":server.OWNER,"iat":now,"exp":now+300,"scope":"openid"}
        data.update(updates)
        return jwt.encode(data,self.key,algorithm="RS256",headers={"typ":"at+jwt","kid":"test"})
    def test_valid(self):
        self.assertEqual(server.claims(self.token(),self.key.public_key())["sub"],server.OWNER)
    def test_invalid(self):
        for changes in ({"sub":"user_other"},{"aud":"https://other.invalid"},{"aud":[server.RESOURCE,"https://other.invalid"]},{"iss":"https://other.invalid"},{"exp":1},{"scope":"email"}):
            with self.subTest(changes=changes),self.assertRaises(Exception):
                server.claims(self.token(**changes),self.key.public_key())
    def test_signature(self):
        other=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        with self.assertRaises(jwt.InvalidSignatureError):
            server.claims(self.token(),other.public_key())
    def test_session_not_access(self):
        now=int(time.time())
        t=jwt.encode({"iss":server.ISSUER,"aud":server.RESOURCE,"sub":server.OWNER,"iat":now,"exp":now+300,"scope":"openid"},self.key,algorithm="RS256")
        with self.assertRaises(ValueError):server.claims(t,self.key.public_key())
    def test_denial_and_discovery(self):
        c=self.client
        self.assertEqual(c.get(server.META_PATH).json()["resource"],server.RESOURCE)
        self.assertEqual(c.get("/mcp").status_code,401)
        self.assertEqual(c.post("/mcp",headers={"Authorization":"Bearer invalid"},json={}).status_code,401)
        self.assertEqual(c.get("/mcp",headers={"Origin":"https://other.invalid"}).status_code,403)
    def test_protocol_and_tool_list(self):
        h={"Authorization":"Bearer "+self.token(),"Accept":"application/json, text/event-stream"}
        c=self.client
        with patch.object(server.JWKS,"get_signing_key_from_jwt",return_value=SimpleNamespace(key=self.key.public_key())):
            init=c.post("/mcp",headers=h,json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"unit","version":"1"}}})
            self.assertEqual(init.status_code,200,init.text)
            listing=c.post("/mcp",headers=h,json={"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}})
            self.assertEqual(listing.status_code,200,listing.text)
            self.assertEqual({t["name"] for t in listing.json()["result"]["tools"]},set(server.OPS))
            self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in listing.json()["result"]["tools"]))
            with patch.object(server,"ssh_call",return_value={"operation":"ssh_ping","data":{"fixture":True}}) as call:
                response=c.post("/mcp",headers=h,json={"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"ssh_ping","arguments":{}}})
                self.assertEqual(response.status_code,200,response.text)
                self.assertFalse(response.json()["result"].get("isError",False),response.text)
                call.assert_called_once_with("ssh_ping")
    def test_unknown_ssh_command(self):
        with self.assertRaises(ValueError):server.ssh_call("ssh_ping; id")

if __name__=="__main__":unittest.main(verbosity=2)
