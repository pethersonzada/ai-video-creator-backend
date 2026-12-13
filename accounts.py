"""Invite-only local accounts and opaque, revocable bearer sessions. No provider credentials here."""
import os, re, secrets, hashlib, threading, uuid
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr

HASH=PasswordHasher(time_cost=2,memory_cost=19456,parallelism=1)
LOCK=threading.BoundedSemaphore(1)
# Same KDF for nonexistent accounts. Generated once, no usable password.
DUMMY=HASH.hash(secrets.token_urlsafe(32))
def digest(s):return hashlib.sha256(s.encode()).digest()
class Login(BaseModel):
    model_config=ConfigDict(extra="forbid")
    username:str=Field(min_length=3,max_length=254)
    password:SecretStr=Field(min_length=12,max_length=128)
class Register(Login):
    display_name:str|None=Field(default=None,min_length=2,max_length=100)
    invite:SecretStr=Field(min_length=1,max_length=512)
def username_of(name):
    name=name.strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]{3,40}",name):raise HTTPException(422,"Nome de usuário inválido.")
    return name
def email_of(value):
    value=value.strip().lower()
    if len(value)>254 or not re.fullmatch(r'[^@\s]{1,64}@[^@\s.]+(?:\.[^@\s.]+)+',value):raise HTTPException(422,'E-mail inválido.')
    return value

def registration_identity(req):
    if '@' not in req.username:
        return username_of(req.username),None,None
    email=email_of(req.username)
    display=(req.display_name or '').strip()
    if len(display)<2 or any(ord(x)<32 for x in display):raise HTTPException(422,'Informe seu nome.')
    return 'u-'+uuid.uuid4().hex,email,display

class Accounts:
    def __init__(self,connect):self.connect=connect
    def rate(self,name):
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(4210901)")
            db.execute("DELETE FROM auth_attempts WHERE created_at<now()-interval '15 minutes'")
            total,individual=db.execute("SELECT count(*),count(*) FILTER(WHERE username=%s) FROM auth_attempts",(name,)).fetchone()
            if total>=120 or individual>=10:raise HTTPException(429,"Muitas tentativas. Tente mais tarde.")
            db.execute("INSERT INTO auth_attempts(username) VALUES(%s)",(name,))
    def issue(self,db,account):
        token=secrets.token_urlsafe(32)
        db.execute("DELETE FROM account_sessions WHERE expires_at<=now()")
        db.execute("DELETE FROM account_sessions WHERE token_hash IN (SELECT token_hash FROM account_sessions WHERE account_id=%s ORDER BY created_at DESC OFFSET 4)",(account,))
        db.execute("INSERT INTO account_sessions(token_hash,account_id,expires_at) VALUES(%s,%s,now()+interval '8 hours')",(digest(token),account))
        return token
    def register(self,req):
        name,email,display=registration_identity(req);self.rate(email or name)
        if not LOCK.acquire(blocking=False):raise HTTPException(429,"Autenticação ocupada.")
        try:hashed=HASH.hash(req.password.get_secret_value())
        finally:LOCK.release()
        account=uuid.uuid4();provided=req.invite.get_secret_value()
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(4210902)")
            count=db.execute("SELECT count(*) FROM accounts").fetchone()[0]
            if count>=100:raise HTTPException(429,"Capacidade de contas atingida.")
            first=count==0
            if first:
                legacy=os.getenv("OWNER_TOKEN","")
                if len(legacy)<32 or not secrets.compare_digest(provided.encode(),legacy.encode()):
                    raise HTTPException(403,"Convite inválido.")
            else:
                invite=db.execute("DELETE FROM account_invites WHERE token_hash=%s AND expires_at>now() RETURNING created_by",(digest(provided),)).fetchone()
                if not invite:raise HTTPException(403,"Convite inválido.")
            if db.execute("SELECT 1 FROM accounts WHERE username=%s OR email=%s",(name,email)).fetchone():raise HTTPException(409,"Identificador indisponível.")
            db.execute("INSERT INTO accounts(id,username,password_hash,admin,email,display_name) VALUES(%s,%s,%s,%s,%s,%s)",(account,name,hashed,first,email,display))
            if first:
                db.execute("SELECT set_config('app.account_id',%s,true),set_config('app.bootstrap','yes',true)",(str(account),))
                db.execute("UPDATE projects SET account_id=%s WHERE account_id IS NULL",(account,))
            return {"token":self.issue(db,account),"username":name,"admin":first}
    def login(self,req):
        name=email_of(req.username) if "@" in req.username else username_of(req.username);self.rate(name)
        with self.connect() as db:row=db.execute("SELECT id,password_hash,admin,username FROM accounts WHERE username=%s OR email=%s",(name,name)).fetchone()
        if not LOCK.acquire(blocking=False):raise HTTPException(429,"Autenticação ocupada.")
        try:
            try:valid=HASH.verify(row[1] if row else DUMMY,req.password.get_secret_value())
            except VerificationError:valid=False
        finally:LOCK.release()
        if not row or not valid:raise HTTPException(401,"Credenciais inválidas.")
        with self.connect() as db:return {"token":self.issue(db,row[0]),"username":row[3],"admin":row[2]}
    def authenticate(self,authorization):
        if not authorization.startswith("Bearer ") or len(authorization)>150:raise HTTPException(401,"Autenticação necessária.")
        h=digest(authorization[7:])
        with self.connect() as db:
            row=db.execute("SELECT a.id,a.username,a.admin,a.email,a.display_name FROM accounts a JOIN account_sessions s ON a.id=s.account_id WHERE s.token_hash=%s AND s.expires_at>now()",(h,)).fetchone()
        if not row:raise HTTPException(401,"Sessão inválida ou expirada.")
        return {"id":row[0],"username":row[1],"admin":row[2],"session":h,"email":row[3],"display_name":row[4]}
    def logout(self,account):
        with self.connect() as db:db.execute("DELETE FROM account_sessions WHERE token_hash=%s AND account_id=%s",(account["session"],account["id"]))
    def invite(self,account):
        if not account["admin"]:raise HTTPException(403,"Somente administrador pode convidar.")
        token=secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute("DELETE FROM account_invites WHERE expires_at<=now()")
            if db.execute("SELECT count(*) FROM account_invites WHERE created_by=%s",(account["id"],)).fetchone()[0]>=10:raise HTTPException(429,"Limite de convites.")
            db.execute("INSERT INTO account_invites(token_hash,created_by,expires_at) VALUES(%s,%s,now()+interval '24 hours')",(digest(token),account["id"]))
        return {"invite":token,"expires_hours":24}
