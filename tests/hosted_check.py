"""Run separately: tests authentication, per-account databases and object isolation."""
import os,tempfile,sys,time,io
from pathlib import Path
os.environ['BIRD_TRACKER_HOSTED']='1'
os.environ['BIRD_TRACKER_DATA']=tempfile.mkdtemp(prefix='bird-hosted-check-')
os.environ['BIRD_TRACKER_SECURE_COOKIE']='0'
os.environ['BIRD_TRACKER_ORIGIN']='https://test.example'
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app,engine,auth
import numpy as np,soundfile as sf
from fastapi.testclient import TestClient
origin={'Origin':'https://test.example'}
a=TestClient(app.app);b=TestClient(app.app);anon=TestClient(app.app)
assert anon.get('/api/state').status_code==401
assert anon.get('/api/export').status_code==401
assert a.post('/api/auth/register',json={'username':'alice','password':'correct horse 12345'}).status_code==403
r=a.post('/api/auth/register',headers=origin,json={'username':'alice','password':'correct horse 12345'});assert r.status_code==200,r.text
code=r.json()['recovery_code'];assert code and 'httponly' in r.headers['set-cookie'].lower()
assert b.post('/api/auth/register',headers=origin,json={'username':'bob','password':'another good phrase 123'}).status_code==200
sa=a.get('/api/state').json();sb=b.get('/api/state').json();ha={**origin,'X-Tracker-Token':sa['token']};hb={**origin,'X-Tracker-Token':sb['token']}
assert sa['token']!=sb['token']
assert a.post('/api/settings',headers=hb,json={'threshold':.9,'margin':.04}).status_code==403
wave=io.BytesIO();sf.write(wave,np.sin(np.arange(144000)/8)*.2,48000,format='WAV')
r=a.post('/api/import',headers=ha,files={'file':('song.wav',wave.getvalue())});assert r.status_code==200,r.text
id=r.json()['id']
assert not b.get('/api/state').json()['recordings']
for endpoint in [f'/api/recordings/{id}/audio']:
 assert b.get(endpoint).status_code==404
 assert anon.get(endpoint).status_code==401
for method,path,body in [('post',f'/api/recordings/{id}/analyze',None),('post',f'/api/recordings/{id}/cancel',None),('delete',f'/api/recordings/{id}',None),('patch',f'/api/recordings/{id}',{'date':'2026-11-24'})]:
 assert getattr(b,method)(path,headers=hb,**({'json':body} if body else {})).status_code==404
# Controlled model output tests job tenant propagation, not model accuracy.
engine.analyze=lambda *args,**kwargs:[dict(start=0,end=3,species='Northern Cardinal',score=.9,embedding=[1.,0.],fine=[1.,0.],version=engine.VERSION,model_hash='test',eligible=True,flags=[],alternatives=[{'species':'Northern Cardinal','score':.9}])]
assert a.post(f'/api/recordings/{id}/analyze',headers=ha).status_code==200
for i in range(100):
 sa=a.get('/api/state').json()
 if sa['recordings'][0]['status']=='complete':break
 time.sleep(.02)
assert sa['events'] and sa['birds']
e=sa['events'][0];bird=sa['birds'][0]
assert not b.get('/api/state').json()['events']
assert b.get(f'/api/events/{e["id"]}/audio').status_code==404
assert b.post(f'/api/events/{e["id"]}/correct',headers=hb,json={'action':'separate'}).status_code==404
assert b.patch(f'/api/birds/{bird["id"]}',headers=hb,json={'species':'Blue Jay','nickname':'x'}).status_code==404
assert b.post(f'/api/birds/{bird["id"]}/merge',headers=hb,json={'action':'merge','target':bird['id']}).status_code==404
assert b.post(f'/api/birds/{bird["id"]}/reviewed',headers=hb).status_code==404
assert b.post('/api/undo',headers=hb).status_code==400
assert b.get('/api/export').json()['recordings']==[]
assert a.post('/api/settings',headers={**ha,'Origin':'https://evil.example'},json={'threshold':.9,'margin':.04}).status_code==403
# Per-account deduplication: same audio is valid in a different account.
r=b.post('/api/import',headers=hb,files={'file':('song.wav',wave.getvalue())});assert r.status_code==200 and not r.json().get('duplicate')
# Recovery rotates all sessions; old session cannot read private data.
oldcookies=dict(a.cookies)
r=anon.post('/api/auth/recover',headers=origin,json={'username':'alice','password':'new correct phrase 6789','recovery_code':code});assert r.status_code==200,r.text
assert a.get('/api/state').status_code==401
assert anon.get('/api/state').json()['recordings'][0]['id']==id
hnew={**origin,'X-Tracker-Token':anon.get('/api/state').json()['token']}
assert anon.post('/api/auth/logout',headers=hnew).status_code==200
assert anon.get('/api/state').status_code==401
assert a.post('/api/auth/login',headers=origin,json={'username':'alice','password':'new correct phrase 6789'}).status_code==200
assert a.get('/api/state').json()['recordings'][0]['id']==id
assert len(list((app.DATA/'users').glob('*/tracker.sqlite3')))==2
print('PASS: registration, login, logout, recovery, session revocation, CSRF, private media, export/correction/job isolation, separate SQLite collections, cross-user deduplication.')
