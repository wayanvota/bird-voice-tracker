"""Password accounts, recovery codes, hashed sessions, and isolated collection contexts."""
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from contextvars import ContextVar
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

HOSTED=os.environ.get('BIRD_TRACKER_HOSTED')=='1'
ROOT=Path(os.environ.get('BIRD_TRACKER_DATA',Path(__file__).parent/'data'))
CURRENT=ContextVar('account',default=None)
CURRENT_CSRF=ContextVar('csrf',default='')
CURRENT_NAME=ContextVar('username',default='')
COOKIE_PATH=os.environ.get('BIRD_TRACKER_COOKIE_PATH','/')
SECURE=os.environ.get('BIRD_TRACKER_SECURE_COOKIE','1')=='1'
PUBLIC_ORIGIN=os.environ.get('BIRD_TRACKER_ORIGIN','').rstrip('/')
AUTH_LOCK=threading.RLock()
ROOT.mkdir(parents=True,exist_ok=True)

def conn():
    c=sqlite3.connect(ROOT/'accounts.sqlite3',timeout=15)
    c.row_factory=sqlite3.Row
    return c

if HOSTED:
    with conn() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,username TEXT UNIQUE,password TEXT,recovery TEXT,created REAL);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id TEXT,csrf TEXT,expires REAL);
        CREATE TABLE IF NOT EXISTS limits(key TEXT PRIMARY KEY,start REAL,count INTEGER);
        ''')


def digest(s):return hashlib.sha256(s.encode()).hexdigest()
def password_hash(password):
    salt=secrets.token_bytes(16)
    key=hashlib.scrypt(password.encode(),salt=salt,n=16384,r=8,p=1,dklen=32,maxmem=64*1024*1024)
    return salt.hex()+':'+key.hex()
def verify(password,encoded):
    salt,key=encoded.split(':')
    actual=hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1,dklen=32,maxmem=64*1024*1024)
    return hmac.compare_digest(actual.hex(),key)

DUMMY=password_hash('not-a-real-account-password')

def rate(key,maximum,seconds):
    with AUTH_LOCK,conn() as c:
        c.execute('DELETE FROM limits WHERE start<?',(time.time()-86400,))
        row=c.execute('SELECT * FROM limits WHERE key=?',(key,)).fetchone()
        if row and row['start']>time.time()-seconds:
            if row['count']>=maximum:raise HTTPException(429,'Too many attempts. Please try again later.')
            c.execute('UPDATE limits SET count=count+1 WHERE key=?',(key,))
        else:c.execute('INSERT OR REPLACE INTO limits VALUES(?,?,1)',(key,time.time()))


def authenticate(request):
    token=request.cookies.get('bird_session','')
    if not token:return None
    with conn() as c:
        c.execute('DELETE FROM sessions WHERE expires<?',(time.time(),))
        row=c.execute('SELECT s.*,u.username FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>?',(digest(token),time.time())).fetchone()
        return dict(row) if row else None


def session_response(user_id,username,recovery=None):
    token=secrets.token_urlsafe(48);csrf=secrets.token_urlsafe(32)
    with conn() as c:
        c.execute('INSERT INTO sessions VALUES(?,?,?,?)',(digest(token),user_id,csrf,time.time()+7*86400))
        c.execute('DELETE FROM sessions WHERE expires<?',(time.time(),))
    response=JSONResponse({'username':username,'recovery_code':recovery})
    response.set_cookie('bird_session',token,httponly=True,secure=SECURE,samesite='strict',max_age=7*86400,path=COOKIE_PATH)
    response.headers['Cache-Control']='no-store'
    return response

class Credentials(BaseModel):
    username:str=Field(min_length=3,max_length=32)
    password:str=Field(min_length=12,max_length=128)
class Recovery(Credentials):
    recovery_code:str=Field(min_length=20,max_length=100)

router=APIRouter(prefix='/api/auth')

@router.get('/status')
def status(request:Request):
    if not HOSTED:return {'hosted':False}
    s=authenticate(request)
    return {'hosted':True,'signed_in':bool(s),'username':s['username'] if s else None}

def username(value):
    value=value.strip().lower()
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{2,31}',value):raise HTTPException(400,'Use 3–32 lowercase letters, numbers, underscores, or hyphens for your username.')
    return value

def ip(request):return request.client.host if request.client else 'unknown'

@router.post('/register')
def register(request:Request,body:Credentials):
    if not HOSTED:raise HTTPException(404)
    rate('register:'+ip(request),5,3600)
    name=username(body.username);key=password_hash(body.password);code=secrets.token_urlsafe(32);user_id=secrets.token_hex(16)
    with AUTH_LOCK,conn() as c:
        if c.execute('SELECT count(*) FROM users').fetchone()[0]>=int(os.environ.get('BIRD_TRACKER_MAX_ACCOUNTS','500')):
            raise HTTPException(503,'Registration is temporarily full. Please try again later.')
        try:c.execute('INSERT INTO users VALUES(?,?,?,?,?)',(user_id,name,key,digest(code),time.time()))
        except sqlite3.IntegrityError:raise HTTPException(409,'That username is unavailable.')
    return session_response(user_id,name,code)

@router.post('/login')
def login(request:Request,body:Credentials):
    if not HOSTED:raise HTTPException(404)
    name=username(body.username)
    rate('login-ip:'+ip(request),20,900);rate('login-user:'+name,12,900)
    with conn() as c:row=c.execute('SELECT * FROM users WHERE username=?',(name,)).fetchone()
    valid=verify(body.password,row['password'] if row else DUMMY)
    if not row or not valid:raise HTTPException(401,'Username or password is incorrect.')
    return session_response(row['id'],name)

@router.post('/recover')
def recover(request:Request,body:Recovery):
    if not HOSTED:raise HTTPException(404)
    rate('recover:'+ip(request),6,3600);name=username(body.username)
    with AUTH_LOCK,conn() as c:
        row=c.execute('SELECT * FROM users WHERE username=?',(name,)).fetchone()
        if not row or not hmac.compare_digest(row['recovery'],digest(body.recovery_code.strip())):
            raise HTTPException(401,'Username or recovery code is incorrect.')
        newcode=secrets.token_urlsafe(32)
        c.execute('UPDATE users SET password=?,recovery=? WHERE id=?',(password_hash(body.password),digest(newcode),row['id']))
        c.execute('DELETE FROM sessions WHERE user_id=?',(row['id'],))
    return session_response(row['id'],name,newcode)

@router.post('/logout')
def logout(request:Request):
    if HOSTED:
        with conn() as c:c.execute('DELETE FROM sessions WHERE token=?',(digest(request.cookies.get('bird_session','')),))
    r=JSONResponse({'ok':True});r.delete_cookie('bird_session',path=COOKIE_PATH,secure=SECURE,httponly=True,samesite='strict');return r
