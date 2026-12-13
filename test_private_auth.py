import os,time,unittest,secrets
from unittest.mock import patch
from urllib.parse import urlparse,parse_qs
from cryptography.hazmat.primitives.asymmetric import rsa
import jwt
from fastapi.testclient import TestClient
from app import app,connect
from accounts import Accounts
from google_oidc import validate_id_token,REDIRECT
from fastapi import HTTPException
CID="test-client.apps.googleusercontent.com"
P1=("google-sub-a","same@example.test","Alice Google","https://lh3.googleusercontent.com/a/test")
P2=("google-sub-new","same@example.test","New Google","")
class GoogleTests(unittest.TestCase):
 def test_signed_claims(self):
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    jwk=jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(),as_dict=True);jwk.update(kid="test",use="sig")
    claims={"iss":"https://accounts.google.com","aud":CID,"exp":int(time.time())+180,"iat":int(time.time()),"sub":P1[0],"email":P1[1],"email_verified":True,"nonce":"nonce","name":P1[2],"picture":P1[3]}
    def sign(changes):return jwt.encode({**claims,**changes},key,algorithm="RS256",headers={"kid":"test"})
    self.assertEqual(validate_id_token(sign({}),{"keys":[jwk]},CID,"nonce"),P1)
    for change in ({"aud":"wrong"},{"iss":"https://evil.test"},{"nonce":"other"},{"exp":int(time.time())-300},{"email_verified":False},{"azp":"wrong"}):
      with self.assertRaises(HTTPException):validate_id_token(sign(change),{"keys":[jwk]},CID,"nonce")
    with self.assertRaises(HTTPException):validate_id_token(sign({}),{"keys":[]},CID,"nonce")
    other=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    with self.assertRaises(HTTPException):validate_id_token(jwt.encode(claims,other,algorithm="RS256",headers={"kid":"test"}),{"keys":[jwk]},CID,"nonce")

 def test_private_api_requires_bearer(self):
    c=TestClient(app)
    for method,path,body in [
      ("GET","/api/auth/status",None),("GET","/api/projects",None),("GET","/api/jobs",None),
      ("GET","/api/ai/providers",None),("GET","/api/ai/usage",None),
      ("GET","/api/production/series",None),("GET","/api/production/ideas",None),
      ("GET","/api/auth/google/profile",None),("POST","/api/auth/logout",{}),
      ("POST","/api/production/jobs",{"operation":"idea","category":"science"})]:
      with self.subTest(path=path):
        self.assertEqual(c.request(method,path,**({"json":body} if body is not None else {})).status_code,401)
