import csv
import hashlib
import io
import json
import os
import secrets
import sqlite3
import subprocess
import threading
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
import shutil
import auth
from datetime import datetime, date, timezone
from pathlib import Path

import imageio_ffmpeg
import soundfile as sf
from fastapi import FastAPI, File, UploadFile, Form, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field
import engine

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get('BIRD_TRACKER_DATA', ROOT / 'data'))
DATA.mkdir(parents=True, exist_ok=True)
INITIALIZED=set()
def data_dir():
    if not auth.HOSTED: return DATA
    tenant=auth.CURRENT.get()
    if not tenant: raise HTTPException(401,'Sign in to access your collection.')
    return DATA/'users'/tenant

LOCK = threading.RLock()
POOL = ThreadPoolExecutor(max_workers=1)
CANCEL = {}
TOKEN = secrets.token_urlsafe(32)
MAX_BYTES = int(os.environ.get('BIRD_TRACKER_MAX_UPLOAD_MB','100' if auth.HOSTED else '250')) * 1024 * 1024
MAX_SECONDS = 600 if auth.HOSTED else 1800
MAX_USER_BYTES = int(os.environ.get('BIRD_TRACKER_USER_STORAGE_MB','500')) * 1024 * 1024
MAX_TOTAL_BYTES = int(os.environ.get('BIRD_TRACKER_TOTAL_STORAGE_MB','10000')) * 1024 * 1024
SLOTS=threading.BoundedSemaphore(8)
UPLOADS=threading.BoundedSemaphore(2)

def used_bytes(path):
    return sum(p.stat().st_size for p in path.rglob('*') if p.is_file()) if path.exists() else 0

def storage_check():
    if auth.HOSTED:
        if used_bytes(data_dir())>MAX_USER_BYTES: raise HTTPException(413,'Your collection has reached its 500 MB allowance. Delete recordings to make space.')
        if used_bytes(DATA)>MAX_TOTAL_BYTES or shutil.disk_usage(DATA).free < 1024*1024*1024: raise HTTPException(503,'Storage is temporarily full. Please try again later.')


@contextmanager
def db():
    with LOCK:
        directory=data_dir()
        directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        (directory/'audio').mkdir(exist_ok=True,mode=0o700)
        path=directory/'tracker.sqlite3'
        c = sqlite3.connect(path,timeout=20)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        if str(path) not in INITIALIZED:
            c.executescript(SCHEMA)
            c.execute("UPDATE recordings SET status='interrupted',error='App restarted during analysis. Retry to continue.' WHERE status IN ('queued','analyzing')")
            c.execute("INSERT OR IGNORE INTO settings VALUES('threshold','0.91')")
            c.execute("INSERT OR IGNORE INTO settings VALUES('margin','0.04')")
            c.commit()
            INITIALIZED.add(str(path))
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

SCHEMA='''
    CREATE TABLE IF NOT EXISTS recordings(id TEXT PRIMARY KEY,name TEXT,hash TEXT UNIQUE,date TEXT,place TEXT,
      imported TEXT,duration REAL,status TEXT,progress INTEGER DEFAULT 0,error TEXT DEFAULT '',generation INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS birds(id TEXT PRIMARY KEY,species TEXT,nickname TEXT DEFAULT '',created TEXT,review INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,recording_id TEXT REFERENCES recordings(id) ON DELETE CASCADE,
      bird_id TEXT REFERENCES birds(id),start REAL,end REAL,species TEXT,score REAL,details TEXT,state TEXT,locked INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY AUTOINCREMENT,action TEXT,before TEXT,created TEXT);
    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
    '''

app = FastAPI(title='Bird Voice Tracker', docs_url=None, redoc_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=os.environ.get('BIRD_TRACKER_HOSTS','127.0.0.1,localhost,testserver').split(','))

app.include_router(auth.router)

@app.get('/api/health')
def health(): return {'status':'ok','version':'0.2','hosted':auth.HOSTED}

@app.middleware('http')
async def access_control(request: Request, call_next):
    path=request.url.path
    public=path in ('/','/api/health','/api/auth/status','/api/auth/login','/api/auth/register','/api/auth/recover') or path.startswith('/static/')
    acct=csrf=name=None
    try:
        if auth.HOSTED:
            if request.method not in ('GET','HEAD','OPTIONS') and path.startswith('/api/'):
                if request.headers.get('transfer-encoding'):
                    return Response('Chunked uploads are not supported. Select an audio file in the app.',411)
                if path!='/api/import':
                    try: size=int(request.headers.get('content-length','0'))
                    except ValueError: size=999999
                    if size>16384:return Response('Request is too large.',413)
            if request.method not in ('GET','HEAD','OPTIONS'):
                if request.headers.get('origin') != auth.PUBLIC_ORIGIN:
                    return Response('Request origin is not allowed.',403)
            session=auth.authenticate(request)
            if not public and not session:
                return Response(json.dumps({'detail':'Sign in to access your collection.'}),401,media_type='application/json')
            if session:
                acct=auth.CURRENT.set(session['user_id']);csrf=auth.CURRENT_CSRF.set(session['csrf']);name=auth.CURRENT_NAME.set(session['username'])
            if request.method not in ('GET','HEAD','OPTIONS') and not public:
                if not session or not secrets.compare_digest(request.headers.get('x-tracker-token',''),session['csrf']):
                    return Response('Session verification failed. Refresh and try again.',403)
            if path=='/api/import' and request.method=='POST':
                try: length=int(request.headers.get('content-length','0'))
                except ValueError: length=0
                if length<=0 or length>MAX_BYTES+1024*1024:return Response('Upload must include a valid size below the upload limit.',413)
                auth.rate('upload:'+session['user_id'],15,3600)
        elif request.method not in ('GET','HEAD','OPTIONS') and request.headers.get('x-tracker-token') != TOKEN:
            return Response('Open the application locally and try again.',403)
        r = await call_next(request)
        r.headers['X-Content-Type-Options']='nosniff'
        r.headers['Referrer-Policy']='no-referrer'
        r.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        if path.startswith('/api/'):
            r.headers['Cache-Control']='no-store, private'
        return r
    except HTTPException as e:
        return Response(json.dumps({'detail':e.detail}),e.status_code,media_type='application/json')
    finally:
        if acct is not None:auth.CURRENT.reset(acct)
        if csrf is not None:auth.CURRENT_CSRF.reset(csrf)
        if name is not None:auth.CURRENT_NAME.reset(name)


def now(): return datetime.now(timezone.utc).isoformat()
def uid(): return uuid.uuid4().hex

def get(c, table, id):
    row = c.execute(f'SELECT * FROM {table} WHERE id=?', (id,)).fetchone()
    if not row: raise HTTPException(404, 'Item not found')
    return dict(row)


def snapshot(c, action):
    # Undo only correction state; never copies raw audio or feature vectors.
    before = {'birds': [dict(r) for r in c.execute('SELECT * FROM birds')],
              'events': [dict(r) for r in c.execute('SELECT id,bird_id,species,state,locked FROM events')]}
    c.execute('INSERT INTO history(action,before,created) VALUES(?,?,?)',(action,json.dumps(before),now()))


def busy(c):
    if c.execute("SELECT 1 FROM recordings WHERE status IN ('queued','analyzing')").fetchone():
        raise HTTPException(409, 'Wait for analysis to finish or cancel it before correcting the library.')


def public_event(row):
    e = dict(row)
    d = json.loads(e.pop('details'))
    e.update({k: v for k,v in d.items() if k not in ('embedding','fine')})
    return e

@app.get('/api/state')
def state():
    with db() as c:
        rec = [dict(r) for r in c.execute('SELECT * FROM recordings ORDER BY imported DESC')]
        events = [public_event(r) for r in c.execute('SELECT * FROM events ORDER BY start')]
        birds = []
        for row in c.execute('SELECT * FROM birds ORDER BY created,id'):
            b = dict(row)
            ev = [e for e in events if e['bird_id']==b['id'] and e['state']!='excluded']
            if not ev: continue
            dates = sorted({r['date'] for r in rec if r['date'] and any(e['recording_id']==r['id'] for e in ev)})
            b.update(events=len(ev),recordings=len({e['recording_id'] for e in ev}),dates=dates)
            birds.append(b)
        # Stable ordinal comes from creation order, not the currently filtered collection.
        allbirds = [dict(r) for r in c.execute('SELECT * FROM birds ORDER BY created,id')]
        counts={}
        labels={}
        for b in allbirds:
            counts[b['species']]=counts.get(b['species'],0)+1
            labels[b['id']]=b['nickname'] or f"{b['species']} {counts[b['species']]}"
        for b in birds: b['label']=labels[b['id']]
        h=c.execute('SELECT id,action FROM history ORDER BY id DESC LIMIT 1').fetchone()
        return dict(token=auth.CURRENT_CSRF.get() if auth.HOSTED else TOKEN,username=auth.CURRENT_NAME.get(),hosted=auth.HOSTED,recordings=rec,events=events,birds=birds,settings={r['key']:float(r['value']) for r in c.execute('SELECT * FROM settings')},undo=dict(h) if h else None,version=engine.VERSION)


def decode(src, dest):
    cmd=[imageio_ffmpeg.get_ffmpeg_exe(),'-nostdin','-v','error','-protocol_whitelist','file,pipe',
         '-format_whitelist','wav,mp3,mov,flac,ogg,aac,matroska,webm,aiff','-i',str(src),'-t',str(MAX_SECONDS+1),'-vn','-ac','1','-ar','48000','-c:a','pcm_s16le','-y',str(dest)]
    proc=subprocess.run(cmd,capture_output=True,timeout=180)
    if proc.returncode: raise ValueError('Cannot decode this audio file. Try exporting it as M4A, MP3, or WAV.')
    info=sf.info(dest)
    if info.duration > MAX_SECONDS: raise ValueError(f'Please split recordings longer than {MAX_SECONDS//60} minutes before importing.')
    if info.duration < .35: raise ValueError('Recording must be at least 0.35 seconds long.')
    return info.duration

@app.post('/api/import')
def upload(file: UploadFile=File(...), recorded: str=Form(''), place: str=Form('')):
    if recorded:
        try: date.fromisoformat(recorded)
        except ValueError: raise HTTPException(400,'Use a valid recording date.')
    with db() as c: pass
    storage_check()
    if not UPLOADS.acquire(blocking=False): raise HTTPException(429,'Uploads are busy. Please try again shortly.')
    id=uid(); src=data_dir()/'audio'/f'{id}.original'; wav=data_dir()/'audio'/f'{id}.wav'
    try:
        h=hashlib.sha256(); size=0
        with src.open('wb') as f:
            while chunk:=file.file.read(1024*1024):
                size+=len(chunk)
                if size>MAX_BYTES: raise ValueError(f'File exceeds the {MAX_BYTES//1024//1024} MB limit.')
                h.update(chunk); f.write(chunk)
        digest=h.hexdigest()
        with db() as c:
            old=c.execute('SELECT id,name FROM recordings WHERE hash=?',(digest,)).fetchone()
            if old:
                src.unlink(missing_ok=True)
                return {'duplicate':True,'id':old['id'],'name':old['name']}
        duration=decode(src,wav)
        storage_check()
        with db() as c:
            c.execute('INSERT INTO recordings(id,name,hash,date,place,imported,duration,status) VALUES(?,?,?,?,?,?,?,?)',
                      (id,Path(file.filename or 'Recording').name[:240],digest,recorded,place[:200],now(),duration,'ready'))
        return {'id':id}
    except Exception as e:
        src.unlink(missing_ok=True); wav.unlink(missing_ok=True)
        if isinstance(e,sqlite3.IntegrityError): raise HTTPException(409,'This recording was already imported.')
        raise HTTPException(400,str(e.detail) if isinstance(e,HTTPException) else str(e))
    finally:
        UPLOADS.release()


def run_job(*args):
    try:worker(*args)
    finally:SLOTS.release()

def reserve_job(c):
    if auth.HOSTED:
        if c.execute("SELECT count(*) FROM recordings WHERE status IN ('queued','analyzing')").fetchone()[0]>=2:
            raise HTTPException(429,'Two recordings are already queued for your account.')
        auth.rate('analysis:'+auth.CURRENT.get(),20,86400)
    if not SLOTS.acquire(blocking=False):raise HTTPException(429,'The analysis queue is full. Please try again shortly.')

def worker(id, generation, start=None, end=None):
    flag=CANCEL[id]
    def progress(n):
        with db() as c:
            c.execute("UPDATE recordings SET status='analyzing',progress=? WHERE id=? AND generation=?",(n,id,generation))
    try:
        progress(1)
        items=engine.analyze(data_dir()/'audio'/f'{id}.wav',progress,flag.is_set,start,end)
        with db() as c:
            rec=get(c,'recordings',id)
            if flag.is_set() or rec['generation']!=generation: raise InterruptedError('Analysis canceled')
            # No silent rewrite: complete recordings cannot be reanalyzed in v1.
            gallery={}
            for r in c.execute("SELECT e.*, b.species AS profile_species FROM events e JOIN birds b ON b.id=e.bird_id WHERE e.state!='excluded' AND b.review=0"):
                d=json.loads(r['details']); d['species']=r['profile_species']
                if d.get('eligible'): gallery.setdefault(r['bird_id'],[]).append(d)
            params={r['key']:float(r['value']) for r in c.execute('SELECT * FROM settings')}
            for event in items:
                bird, result, candidates=engine.choose(event,gallery,params['threshold'],params['margin'])
                if result=='new_candidate':
                    bird=uid()
                    c.execute('INSERT INTO birds(id,species,created) VALUES(?,?,?)',(bird,event['species'],now()))
                event['candidates']=candidates; event['parameters']=params
                if bird: gallery.setdefault(bird,[]).append(event)
                c.execute('INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (uid(),id,bird,event['start'],event['end'],event['species'],event['score'],json.dumps(event),result,0))
            c.execute("UPDATE recordings SET status='complete',progress=100,error=? WHERE id=?",('' if items else 'No usable bird vocalizations detected. You can select an excerpt manually.',id))
            # Later imports invalidate full-library correction snapshots safely.
            c.execute('DELETE FROM history')
    except Exception as e:
        with db() as c:
            c.execute('UPDATE recordings SET status=?,error=? WHERE id=? AND generation=?',
                      ('canceled' if isinstance(e,InterruptedError) else 'failed', str(e)[:600],id,generation))

class Segment(BaseModel):
    start: float=Field(ge=0)
    end: float=Field(gt=0)

@app.post('/api/recordings/{id}/analyze')
def analyze(id:str):
    with db() as c:
        r=get(c,'recordings',id)
        if r['status'] in ('queued','analyzing','complete') or c.execute('SELECT 1 FROM events WHERE recording_id=?',(id,)).fetchone(): raise HTTPException(409,'Already analyzed or in progress. Add a manual excerpt for missed audio.')
        reserve_job(c)
        generation=r['generation']+1
        c.execute("UPDATE recordings SET status='queued',progress=0,error='',generation=? WHERE id=?",(generation,id))
        CANCEL[id]=threading.Event()
        POOL.submit(copy_context().run,run_job,id,generation)
    return {'ok':True}

@app.post('/api/recordings/{id}/segment')
def segment(id:str, s:Segment):
    with db() as c:
        busy(c); r=get(c,'recordings',id)
        if s.end<=s.start or s.end>r['duration'] or s.end-s.start>3: raise HTTPException(400,'Choose an excerpt of up to 3 seconds within the recording.')
        if c.execute('SELECT 1 FROM events WHERE recording_id=? AND start<? AND end>?',(id,s.end,s.start)).fetchone():
            raise HTTPException(409,'An analyzed excerpt already overlaps this selection. Exclude it if needed; select a different range.')
        reserve_job(c)
        gen=r['generation']+1
        c.execute("UPDATE recordings SET status='queued',progress=0,generation=? WHERE id=?",(gen,id))
        CANCEL[id]=threading.Event(); POOL.submit(copy_context().run,run_job,id,gen,s.start,s.end)
    return {'ok':True}

@app.post('/api/recordings/{id}/cancel')
def cancel(id:str):
    with db() as c: get(c,'recordings',id)
    if id in CANCEL: CANCEL[id].set()
    return {'ok':True}

class Metadata(BaseModel):
    date:str=''
    place:str=Field(default='',max_length=200)

@app.patch('/api/recordings/{id}')
def metadata(id:str,m:Metadata):
    if m.date:
        try: date.fromisoformat(m.date)
        except ValueError: raise HTTPException(400,'Invalid recording date')
    with db() as c:
        get(c,'recordings',id)
        c.execute('UPDATE recordings SET date=?,place=? WHERE id=?',(m.date,m.place,id))
    return {'ok':True}

@app.delete('/api/recordings/{id}')
def delete(id:str):
    with db() as c:
        busy(c); get(c,'recordings',id)
        c.execute('DELETE FROM recordings WHERE id=?',(id,))
        c.execute('DELETE FROM history')
        c.execute('DELETE FROM birds WHERE id NOT IN (SELECT bird_id FROM events WHERE bird_id IS NOT NULL)')
    for ext in ['original','wav']: (data_dir()/'audio'/f'{id}.{ext}').unlink(missing_ok=True)
    return {'ok':True}

@app.get('/api/recordings/{id}/audio')
def audio(id:str):
    with db() as c: get(c,'recordings',id)
    return FileResponse(data_dir()/'audio'/f'{id}.wav',media_type='audio/wav')

@app.get('/api/events/{id}/audio')
def excerpt(id:str):
    with db() as c: e=get(c,'events',id)
    with sf.SoundFile(data_dir()/'audio'/f"{e['recording_id']}.wav") as f:
        f.seek(round(e['start']*engine.SR)); a=f.read(round((e['end']-e['start'])*engine.SR))
    out=io.BytesIO(); sf.write(out,a,engine.SR,format='WAV')
    return Response(out.getvalue(),media_type='audio/wav')

class Correction(BaseModel):
    action:str
    target:str=''

@app.post('/api/events/{id}/correct')
def correct(id:str,edit:Correction):
    with db() as c:
        busy(c); e=get(c,'events',id)
        if edit.action not in ('separate','link','exclude'): raise HTTPException(400,'Unknown correction')
        target=None
        if edit.action=='link':
            b=get(c,'birds',edit.target); target=b['id']
        snapshot(c,'Corrected an encounter')
        if edit.action=='separate':
            target=uid(); c.execute('INSERT INTO birds(id,species,created) VALUES(?,?,?)',(target,e['species'],now()))
        c.execute('UPDATE events SET bird_id=?,state=?,locked=1 WHERE id=?',
                  (target,'excluded' if edit.action=='exclude' else 'user_linked',id))
    return {'ok':True}

class BirdEdit(BaseModel):
    nickname:str=Field(default='',max_length=100)
    species:str=Field(min_length=1,max_length=120)

@app.patch('/api/birds/{id}')
def edit_bird(id:str,b:BirdEdit):
    with db() as c:
        busy(c); old=get(c,'birds',id); snapshot(c,'Edited a bird profile')
        changed=b.species!=old['species']
        c.execute('UPDATE birds SET nickname=?,species=?,review=? WHERE id=?',(b.nickname.strip(),b.species.strip(),int(changed or old['review']),id))
    return {'ok':True}

@app.post('/api/birds/{id}/reviewed')
def reviewed(id:str):
    with db() as c:
        busy(c); get(c,'birds',id); snapshot(c,'Reviewed species correction')
        c.execute('UPDATE birds SET review=0 WHERE id=?',(id,))
    return {'ok':True}

@app.post('/api/birds/{id}/merge')
def merge(id:str,edit:Correction):
    with db() as c:
        busy(c); a=get(c,'birds',id); b=get(c,'birds',edit.target)
        if id==edit.target: raise HTTPException(400,'Choose a different bird')
        if a['species']!=b['species']: raise HTTPException(400,'Correct the species labels before merging different species.')
        snapshot(c,'Merged bird profiles')
        c.execute("UPDATE events SET bird_id=?,state='user_linked',locked=1 WHERE bird_id=?",(edit.target,id))
    return {'ok':True}

@app.post('/api/undo')
def undo():
    with db() as c:
        busy(c)
        h=c.execute('SELECT * FROM history ORDER BY id DESC LIMIT 1').fetchone()
        if not h: raise HTTPException(400,'No correction to undo')
        s=json.loads(h['before'])
        for b in s['birds']:
            c.execute('INSERT OR REPLACE INTO birds(id,species,nickname,created,review) VALUES(?,?,?,?,?)',tuple(b[k] for k in ('id','species','nickname','created','review')))
        for e in s['events']:
            c.execute('UPDATE events SET bird_id=?,species=?,state=?,locked=? WHERE id=?',tuple(e[k] for k in ('bird_id','species','state','locked','id')))
        keep=[b['id'] for b in s['birds']]
        for row in c.execute('SELECT id FROM birds').fetchall():
            if row['id'] not in keep: c.execute('DELETE FROM birds WHERE id=?',(row['id'],))
        c.execute('DELETE FROM history WHERE id=?',(h['id'],))
    return {'ok':True}

class Settings(BaseModel):
    threshold:float=Field(ge=.75,le=.99)
    margin:float=Field(ge=.01,le=.15)

@app.post('/api/settings')
def settings(s:Settings):
    with db() as c:
        for k,v in s.model_dump().items(): c.execute('UPDATE settings SET value=? WHERE key=?',(str(v),k))
    return {'ok':True}

@app.get('/api/export')
def export(format:str='json'):
    s=state(); s.pop('token'); s.pop('undo')
    if format=='csv':
        out=io.StringIO(); w=csv.writer(out)
        w.writerow(['profile_id','species','recording','recorded_date','start','end','association','algorithm'])
        rec={r['id']:r for r in s['recordings']}; birds={b['id']:b for b in s['birds']}
        def safe(v):
            v=str(v or '')
            return "'"+v if v[:1] in '=+-@\t\r' else v
        for e in s['events']:
            r=rec[e['recording_id']]; b=birds.get(e['bird_id'],{})
            w.writerow([safe(e['bird_id']),safe(b.get('species',e['species'])),safe(r['name']),r['date'],e['start'],e['end'],e['state'],e['version']])
        return Response(out.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="bird-history.csv"'})
    return Response(json.dumps(s,indent=2),media_type='application/json',headers={'Content-Disposition':'attachment; filename="bird-history.json"'})

@app.get('/')
def home(): return FileResponse(ROOT/'static'/'index.html')
if os.environ.get('BIRD_TRACKER_PRELOAD')=='1':engine.load_model()

app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
