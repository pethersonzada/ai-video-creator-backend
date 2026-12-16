import os,time,unittest,tempfile
from pathlib import Path
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
os.environ["AVC_MCP_TEST"]="1"
os.environ["AVC_AUTH0_CLIENT_ID"]="fixture_client_id_123456789"
os.environ["AVC_AUTH0_OWNER_SUB"]="auth0|fixture_owner_12345678"
import policy as p

class Policy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    def token(self,**changes):
        now=int(time.time())
        d={"iss":p.ISSUER,"aud":[p.RESOURCE,p.ISSUER+"userinfo"],"sub":p.OWNER,
           "azp":p.CLIENT,"iat":now,"exp":now+300,"scope":"infra:read infra:files"}
        d.update(changes)
        return jwt.encode(d,self.key,algorithm="RS256",headers={"kid":"fixture","typ":"JWT"})
    def test_valid(self):
        self.assertEqual(p.verify_claims(self.token(),self.key.public_key()),{"infra:read","infra:files"})
    def test_wrong_identity(self):
        for d in ({"sub":"auth0|other"},{"sub":"google-oauth2|other"},{"azp":"other"},{"client_id":"other"},{"gty":"client-credentials"}):
            with self.subTest(d=d),self.assertRaises(Exception):p.verify_claims(self.token(**d),self.key.public_key())
    def test_wrong_audience(self):
        for aud in ("https://other.invalid",[p.RESOURCE,"https://other.invalid"]):
            with self.subTest(aud=aud),self.assertRaises(Exception):p.verify_claims(self.token(aud=aud),self.key.public_key())
    def test_wrong_issuer(self):
        with self.assertRaises(Exception):p.verify_claims(self.token(iss="https://other.invalid"),self.key.public_key())
    def test_expiration_and_not_before(self):
        for d in ({"exp":1},{"nbf":int(time.time())+1000},{"iat":int(time.time())+1000}):
            with self.subTest(d=d),self.assertRaises(Exception):p.verify_claims(self.token(**d),self.key.public_key())
    def test_scope(self):
        with self.assertRaises(ValueError):p.verify_claims(self.token(scope="infra:files"),self.key.public_key())
        self.assertNotIn(p.PROBE,p.verify_claims(self.token(scope="infra:read"),self.key.public_key()))
    def test_wrong_signature(self):
        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        with self.assertRaises(jwt.InvalidSignatureError):p.verify_claims(self.token(),key.public_key())
    def test_real_isolated_file(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)
            a=p.write_probe_at(path)
            self.assertTrue(a["created_and_read"])
            self.assertIn(a["nonce"],(path/"write-probe.json").read_text())
            b=p.write_probe_at(path)
            self.assertNotEqual(a["nonce"],b["nonce"])
            self.assertEqual(list(path.iterdir()),[path/"write-probe.json"])

if __name__=="__main__":unittest.main(verbosity=2)
