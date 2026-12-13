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
from test_queue import accounts,auth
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
 def test_oidc_lifecycle(self):
    with patch.dict(os.environ,{"GOOGLE_CLIENT_ID":CID,"GOOGLE_CLIENT_SECRET":"fake-test-secret","GOOGLE_REDIRECT_URI":REDIRECT}),TestClient(app) as c:
      a,b=accounts(c)
      uid=Accounts(connect).authenticate(a["Authorization"])["id"]
      key="fake-google-test-byok-key"
      self.assertEqual(c.post("/api/ai/providers/groq",headers=a,json={"key":key,"models":["openai/gpt-oss-20b"],"enabled":False}).status_code,200)
      def begin(path="/api/auth/google/start",h=None,extra=None):
        proof=secrets.token_urlsafe(32)
        r=c.post(path,headers=h,json={"browser":proof,**(extra or {})})
        self.assertEqual(r.status_code,200,r.text)
        data=r.json();q=parse_qs(urlparse(data["url"]).query)
        self.assertEqual(q["scope"],["openid email profile"]);self.assertEqual(q["code_challenge_method"],["S256"])
        self.assertEqual(q["redirect_uri"],[REDIRECT])
        return {"browser":proof,"state":data["state"],"code":"simulated-code"}
      def finish(body,identity):
        with patch("google_oidc.exchange",return_value=identity) as exchange:
          result=c.post("/api/auth/google/finish",json=body)
          if result.status_code==200:exchange.assert_called_once()
          return result
      self.assertTrue(c.get("/api/auth/google/status").json()["enabled"])
      self.assertEqual(c.post("/api/auth/google/link",headers=a,json={"browser":secrets.token_urlsafe(32),"password":"wrong password 123"}).status_code,401)
      link=begin("/api/auth/google/link",a,{"password":"test password alice 123"})
      self.assertEqual(finish({**link,"browser":secrets.token_urlsafe(32)},P1).status_code,401)
      r=finish(link,P1);self.assertEqual(r.status_code,200,r.text);a2=auth(r.json()["token"])
      self.assertEqual(Accounts(connect).authenticate(a2["Authorization"])["id"],uid)
      self.assertEqual(c.get("/api/auth/status",headers=a).status_code,401)
      self.assertEqual(finish(link,P1).status_code,401)
      self.assertTrue(c.get("/api/auth/google/profile",headers=a2).json()["linked"])
      self.assertFalse(c.get("/api/auth/google/profile",headers=b).json()["linked"])
      self.assertTrue(c.get("/api/ai/providers",headers=a2).json()["providers"][0]["configured"])
      self.assertFalse(c.get("/api/ai/providers",headers=b).json()["providers"][0]["configured"])
      login=finish(begin(),P1);self.assertEqual(login.status_code,200);a3=auth(login.json()["token"])
      self.assertEqual(Accounts(connect).authenticate(a3["Authorization"])["id"],uid)
      conflict=finish(begin("/api/auth/google/link",b,{"password":"test password bob 12345"}),P1)
      self.assertEqual(conflict.status_code,409)
      start=begin();new=finish(start,P2).json();self.assertEqual(new["status"],"invite_required")
      req={"browser":start["browser"],"ticket":new["ticket"],"username":"google-new","password":"password new google 123","invite":"invalid"}
      self.assertEqual(c.post("/api/auth/google/enroll",json=req).status_code,403)
      invite=c.post("/api/auth/invite",headers=a3).json()["invite"]
      r=c.post("/api/auth/google/enroll",json={**req,"invite":invite});self.assertEqual(r.status_code,201,r.text)
      n=auth(r.json()["token"]);self.assertFalse(r.json()["admin"])
      self.assertFalse(c.get("/api/ai/providers",headers=n).json()["providers"][0]["configured"])
      self.assertEqual(c.post("/api/auth/google/enroll",json={**req,"invite":invite}).status_code,401)
      self.assertEqual(c.post("/api/auth/register",json={"username":"reuse-invite","password":"password reuse 123","invite":invite}).status_code,403)
      r=c.post("/api/auth/google/unlink",headers=a3,json={"password":"test password alice 123"});self.assertEqual(r.status_code,200,r.text)
      a4=auth(r.json()["token"]);self.assertEqual(c.get("/api/auth/status",headers=a2).status_code,401)
      self.assertFalse(c.get("/api/auth/google/profile",headers=a4).json()["linked"])
      self.assertTrue(c.get("/api/ai/providers",headers=a4).json()["providers"][0]["configured"])
      c.post("/api/ai/providers/groq/remove",headers=a4)
      self.assertEqual(c.post("/api/auth/logout",headers=a4).status_code,200)
      self.assertEqual(c.get("/api/auth/status",headers=a4).status_code,401)
      self.assertEqual(c.post("/api/auth/google/start",headers={"Origin":"https://evil.test"},json={"browser":secrets.token_urlsafe(32)}).status_code,403)
