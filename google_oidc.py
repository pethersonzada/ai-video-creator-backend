"""Server-side Google Authorization Code + PKCE. No Google access/refresh tokens persisted."""
import base64,hashlib,json,os,secrets,time,uuid
from urllib.parse import urlencode,urlsplit
import httpx
import jwt
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,SecretStr
from argon2.exceptions import VerificationError
from accounts import Accounts,HASH,LOCK,DUMMY,digest,username_of,registration_identity

REDIRECT="https://ai-video-creator-pearl.vercel.app/oauth-google.html"
AUTH="https://accounts.google.com/o/oauth2/v2/auth"
TOKEN="https://oauth2.googleapis.com/token"
JWKS="https://www.googleapis.com/oauth2/v3/certs"
class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid")
class Start(Strict):
    browser:SecretStr=Field(min_length=43,max_length=128)
class Link(Start):
    password:SecretStr=Field(min_length=12,max_length=128)
class Finish(Start):
    state:SecretStr=Field(min_length=43,max_length=128)
    code:SecretStr=Field(min_length=1,max_length=4096)
class Enrollment(Start):
    ticket:SecretStr=Field(min_length=43,max_length=128)
    username:str=Field(min_length=3,max_length=254)
    display_name:str|None=Field(default=None,min_length=2,max_length=100)
    password:SecretStr=Field(min_length=12,max_length=128)
    invite:SecretStr=Field(min_length=1,max_length=512)
class Password(Strict):
    password:SecretStr=Field(min_length=12,max_length=128)
def config():
    cid=os.getenv("GOOGLE_CLIENT_ID",""); secret=os.getenv("GOOGLE_CLIENT_SECRET",""); redirect=os.getenv("GOOGLE_REDIRECT_URI","")
    if not cid.endswith(".apps.googleusercontent.com") or not secret or redirect!=REDIRECT:
        raise HTTPException(503,"Google ainda não configurado.")
    return cid,secret,redirect
def available():
    try:config();return True
    except HTTPException:return False
def b64(b):return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
def invalid():return HTTPException(401,"Autenticação Google inválida ou expirada.")
def validate_id_token(raw,keys,cid,nonce):
    try:
        if not isinstance(raw,str) or len(raw)>16000:raise ValueError()
        h=jwt.get_unverified_header(raw)
        if h.get("alg")!="RS256" or not isinstance(h.get("kid"),str):raise ValueError()
        choices=[k for k in keys["keys"] if k.get("kid")==h["kid"] and k.get("kty")=="RSA" and k.get("use","sig")=="sig"]
        if len(choices)!=1:raise ValueError()
        key=jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(choices[0]))
        claims=jwt.decode(raw,key,algorithms=["RS256"],audience=cid,options={"require":["iss","aud","exp","iat","sub","nonce","email","email_verified"]},leeway=30)
        if claims["iss"] not in ("https://accounts.google.com","accounts.google.com"):raise ValueError()
        if claims["aud"]!=cid or claims.get("azp",cid)!=cid:raise ValueError()
        if not isinstance(claims["nonce"],str) or not secrets.compare_digest(claims["nonce"],nonce):raise ValueError()
        if claims["email_verified"] is not True:raise ValueError()
        sub,email=claims["sub"],claims["email"]
        if not isinstance(sub,str) or not 1<=len(sub)<=255 or not isinstance(email,str) or not 3<=len(email)<=320:raise ValueError()
        name=claims.get("name","");name=name[:160] if isinstance(name,str) else ""
        picture=claims.get("picture","")
        try:
            u=urlsplit(picture)
            if u.scheme!="https" or u.username or u.password or u.port or not u.hostname or not u.hostname.endswith(".googleusercontent.com") or len(picture)>1024:picture=""
        except (ValueError,TypeError,AttributeError):picture=""
        return (sub,email,name,picture)
    except (jwt.PyJWTError,ValueError,TypeError,KeyError,AttributeError):raise invalid() from None
def exchange(code,verifier,nonce):
    cid,secret,redirect=config()
    try:
        with httpx.Client(timeout=httpx.Timeout(12,connect=5),follow_redirects=False,trust_env=False) as c:
            r=c.post(TOKEN,data={"code":code,"client_id":cid,"client_secret":secret,"redirect_uri":redirect,"grant_type":"authorization_code","code_verifier":verifier})
            if r.status_code!=200:raise invalid()
            raw=r.json()["id_token"]
            keys=c.get(JWKS);keys.raise_for_status()
            return validate_id_token(raw,keys.json(),cid,nonce)
    except (httpx.HTTPError,ValueError,KeyError,TypeError):raise invalid() from None
class Google:
    def __init__(self,connect):self.connect=connect;self.accounts=Accounts(connect)
    def confirm(self,user,password):
        self.accounts.rate(user["username"])
        with self.connect() as db:row=db.execute("SELECT password_hash FROM accounts WHERE id=%s",(user["id"],)).fetchone()
        if not LOCK.acquire(blocking=False):raise HTTPException(429,"Autenticação ocupada.")
        try:
            try:ok=HASH.verify(row[0] if row else DUMMY,password.get_secret_value())
            except VerificationError:ok=False
        finally:LOCK.release()
        if not row or not ok:raise HTTPException(401,"Senha inválida.")
    def start(self,req,user=None):
        cid,_,redirect=config()
        if user:self.confirm(user,req.password)
        self.accounts.rate('oauth:'+digest(req.browser.get_secret_value()).hex())
        state,nonce,verifier=(secrets.token_urlsafe(32) for _ in range(3))
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(4210911)")
            db.execute("DELETE FROM oauth_transactions WHERE expires_at<=now()")
            db.execute("DELETE FROM oauth_enrollments WHERE expires_at<=now()")
            if db.execute("SELECT count(*) FROM oauth_transactions").fetchone()[0]>=100:raise HTTPException(429,"Muitas autenticações pendentes.")
            db.execute("INSERT INTO oauth_transactions VALUES(%s,%s,%s,%s,%s,%s,%s,now()+interval '5 minutes')",
                (digest(state),digest(req.browser.get_secret_value()),nonce,verifier,"link" if user else "login",user["id"] if user else None,user["session"] if user else None))
        return {"url":AUTH+"?"+urlencode({"client_id":cid,"redirect_uri":redirect,"response_type":"code","scope":"openid email profile","state":state,"nonce":nonce,"code_challenge":b64(hashlib.sha256(verifier.encode()).digest()),"code_challenge_method":"S256","access_type":"online","prompt":"select_account"}),"state":state}
    def session(self,db,uid):
        row=db.execute("SELECT username,admin FROM accounts WHERE id=%s",(uid,)).fetchone()
        return {"token":self.accounts.issue(db,uid),"username":row[0],"admin":row[1],"status":"authenticated"}
    def finish(self,req):
        config()
        proof=digest(req.browser.get_secret_value())
        # Consume before any outbound token exchange; retries require fresh authorization.
        with self.connect() as db:
            row=db.execute("DELETE FROM oauth_transactions WHERE state_hash=%s AND browser_hash=%s AND expires_at>now() RETURNING nonce,verifier,mode,account_id,session_hash",(digest(req.state.get_secret_value()),proof)).fetchone()
        if not row:raise invalid()
        identity=exchange(req.code.get_secret_value(),row[1],row[0])
        sub,email,name,picture=identity
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(4210912)")
            current=db.execute("SELECT account_id FROM external_identities WHERE provider='google' AND subject=%s",(sub,)).fetchone()
            if row[2]=="link":
                uid=row[3]
                if not db.execute("SELECT 1 FROM account_sessions WHERE account_id=%s AND token_hash=%s AND expires_at>now() FOR UPDATE",(uid,row[4])).fetchone():raise invalid()
                other=db.execute("SELECT subject FROM external_identities WHERE provider='google' AND account_id=%s",(uid,)).fetchone()
                if (current and current[0]!=uid) or (other and other[0]!=sub):raise HTTPException(409,"Identidade já vinculada. Desvincule com confirmação primeiro.")
                if not current:db.execute("INSERT INTO external_identities(provider,subject,account_id,email,display_name,picture) VALUES('google',%s,%s,%s,%s,%s)",(sub,uid,email,name,picture))
                db.execute("DELETE FROM account_sessions WHERE token_hash=%s",(row[4],))
            elif current:uid=current[0]
            else:
                ticket=secrets.token_urlsafe(32)
                db.execute("DELETE FROM oauth_enrollments WHERE expires_at<=now()")
                if db.execute("SELECT count(*) FROM oauth_enrollments").fetchone()[0]>=100:raise HTTPException(429,"Muitos cadastros pendentes.")
                db.execute("INSERT INTO oauth_enrollments VALUES(%s,%s,%s,%s,%s,%s,now()+interval '5 minutes')",(digest(ticket),proof,*identity))
                return {"status":"invite_required","ticket":ticket,"name":name,"email":email}
            db.execute("UPDATE external_identities SET email=%s,display_name=%s,picture=%s,updated_at=now() WHERE provider='google' AND subject=%s",(email,name,picture,sub))
            return self.session(db,uid)
    def enroll(self,req):
        config()
        name,email,display=registration_identity(req);self.accounts.rate(email or name)
        if not LOCK.acquire(blocking=False):raise HTTPException(429,"Autenticação ocupada.")
        try:hashed=HASH.hash(req.password.get_secret_value())
        finally:LOCK.release()
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(4210902)")
            db.execute("SELECT pg_advisory_xact_lock(4210912)")
            row=db.execute("SELECT subject,email,display_name,picture FROM oauth_enrollments WHERE ticket_hash=%s AND browser_hash=%s AND expires_at>now() FOR UPDATE",(digest(req.ticket.get_secret_value()),digest(req.browser.get_secret_value()))).fetchone()
            if not row:raise invalid()
            if email is not None and email!=row[1].strip().lower():raise HTTPException(422,"Use o e-mail verificado pelo Google.")
            if db.execute("SELECT 1 FROM external_identities WHERE provider='google' AND subject=%s",(row[0],)).fetchone():raise HTTPException(409,"Identidade já cadastrada.")
            count=db.execute("SELECT count(*) FROM accounts").fetchone()[0]
            if count==0:raise HTTPException(403,"Crie primeiro a conta administrativa pelo cadastro tradicional.")
            if count>=100:raise HTTPException(429,"Capacidade de contas atingida.")
            if db.execute("SELECT 1 FROM accounts WHERE username=%s OR email=%s",(name,email)).fetchone():raise HTTPException(409,"Nome indisponível.")
            if not db.execute("DELETE FROM account_invites WHERE token_hash=%s AND expires_at>now() RETURNING created_by",(digest(req.invite.get_secret_value()),)).fetchone():raise HTTPException(403,"Convite inválido.")
            uid=uuid.uuid4()
            db.execute("INSERT INTO accounts(id,username,password_hash,admin,email,display_name) VALUES(%s,%s,%s,false,%s,%s)",(uid,name,hashed,email,display))
            db.execute("INSERT INTO external_identities(provider,subject,account_id,email,display_name,picture) VALUES('google',%s,%s,%s,%s,%s)",(row[0],uid,*row[1:]))
            db.execute("DELETE FROM oauth_enrollments WHERE ticket_hash=%s",(digest(req.ticket.get_secret_value()),))
            return self.session(db,uid)
    def profile(self,user):
        with self.connect() as db:row=db.execute("SELECT email,display_name,picture FROM external_identities WHERE provider='google' AND account_id=%s",(user["id"],)).fetchone()
        return {"linked":bool(row),"email":row[0] if row else None,"name":row[1] if row else None,"picture":row[2] if row else None}
    def unlink(self,user,req):
        self.confirm(user,req.password)
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(4210912)")
            if not db.execute("SELECT 1 FROM account_sessions WHERE account_id=%s AND token_hash=%s AND expires_at>now() FOR UPDATE",(user["id"],user["session"])).fetchone():raise invalid()
            db.execute("DELETE FROM external_identities WHERE provider='google' AND account_id=%s",(user["id"],))
            db.execute("DELETE FROM account_sessions WHERE account_id=%s",(user["id"],))
            return self.session(db,user["id"])
