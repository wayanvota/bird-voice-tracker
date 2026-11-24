import os
import tempfile
os.environ['BIRD_TRACKER_DATA']=tempfile.mkdtemp(prefix='bird-tests-')
import io
import time
import numpy as np
import soundfile as sf
import pytest
from fastapi.testclient import TestClient
import app
import engine

client=TestClient(app.app)
headers={'X-Tracker-Token':app.TOKEN}

def wav(freq=2000):
    b=io.BytesIO();t=np.arange(48000*3)/48000
    sf.write(b,.2*np.sin(2*np.pi*freq*t),48000,format='WAV');return b.getvalue()

def upload(name='test.wav',payload=None):
    return client.post('/api/import',headers=headers,files={'file':(name,payload or wav(),'audio/wav')},data={'recorded':'2026-11-01'})

def event(v,species='Northern Cardinal'):
    return dict(start=0.,end=3.,species=species,score=.9,embedding=v,fine=v,version=engine.VERSION,model_hash='test-only',eligible=True,flags=[],alternatives=[{'species':species,'score':.9}])

def wait(id):
    for _ in range(100):
        r=next(x for x in client.get('/api/state').json()['recordings'] if x['id']==id)
        if r['status'] not in ('queued','analyzing'): return r
        time.sleep(.05)
    pytest.fail('Worker timed out')

def test_mutation_token_and_host():
    assert client.post('/api/settings',json={'threshold':.9,'margin':.04}).status_code==403
    assert client.get('/',headers={'host':'evil.example'}).status_code==400

def test_corrupt_duplicate_and_original():
    assert upload('bad.mp3',b'garbage').status_code==400
    r=upload();assert r.status_code==200
    id=r.json()['id'];assert upload().json()['duplicate']
    assert (app.DATA/'audio'/f'{id}.original').read_bytes()==wav()
    assert client.get(f'/api/recordings/{id}/audio').status_code==200
    assert upload('x.wav',wav(3000)).status_code==200

def test_match_abstain_and_species():
    e=event([1.,0.]);g={'a':[e]}
    assert engine.choose(e,g)[0]=='a'
    assert engine.choose(e,{'a':[e],'b':[e]})[1]=='uncertain'
    assert engine.choose(event([0.,1.]),g)[1]=='new_candidate'
    assert engine.choose(event([1.,0.],'Blue Jay'),g)[0] is None
    weak={**e,'eligible':False};assert engine.choose(weak,g)[1]=='uncertain'
    older={**e,'version':'incompatible'};assert engine.choose(e,{'a':[older]})[0] is None

def test_pipeline_corrections_undo_and_export(monkeypatch):
    monkeypatch.setattr(engine,'analyze',lambda *a,**k:[event([1.,0.])])
    r=upload('flow.wav',wav(4000)).json();id=r['id']
    assert client.post(f'/api/recordings/{id}/analyze',headers=headers).status_code==200
    assert wait(id)['status']=='complete'
    s=client.get('/api/state').json();e=next(e for e in s['events'] if e['recording_id']==id);bird=e['bird_id']
    r2=upload('flow2.wav',wav(5000)).json()['id']
    client.post(f'/api/recordings/{r2}/analyze',headers=headers);assert wait(r2)['status']=='complete'
    s=client.get('/api/state').json();e2=next(e for e in s['events'] if e['recording_id']==r2)
    assert e2['bird_id']==bird and e2['state']=='possible_repeat'
    assert client.post(f'/api/events/{e2["id"]}/correct',headers=headers,json={'action':'separate'}).status_code==200
    assert client.post('/api/undo',headers=headers).status_code==200
    s=client.get('/api/state').json();assert next(e for e in s['events'] if e['id']==e2['id'])['bird_id']==bird
    assert client.patch(f'/api/birds/{bird}',headers=headers,json={'species':'Blue Jay','nickname':'Garden visitor'}).status_code==200
    s=client.get('/api/state').json();assert next(b for b in s['birds'] if b['id']==bird)['review']==1
    assert client.post('/api/undo',headers=headers).status_code==200
    assert client.get('/api/export?format=csv').status_code==200
    assert 'token' not in client.get('/api/export').json()
    assert client.get(f'/api/events/{e["id"]}/audio').headers['content-type']=='audio/wav'
    assert client.post(f'/api/recordings/{id}/analyze',headers=headers).status_code==409
    assert client.delete(f'/api/recordings/{id}',headers=headers).status_code==200
    assert not (app.DATA/'audio'/f'{id}.original').exists()

def test_cancel_and_failure(monkeypatch):
    def fail(*a,**k): raise RuntimeError('Model unavailable')
    monkeypatch.setattr(engine,'analyze',fail)
    id=upload('failure.wav',wav(6000)).json()['id']
    client.post(f'/api/recordings/{id}/analyze',headers=headers)
    assert wait(id)['status']=='failed'
    assert (app.DATA/'audio'/f'{id}.original').exists()
    def slow(path,progress,canceled,*a):
        for _ in range(40):
            if canceled(): raise InterruptedError('Analysis canceled')
            time.sleep(.01)
        return []
    monkeypatch.setattr(engine,'analyze',slow)
    client.post(f'/api/recordings/{id}/analyze',headers=headers)
    client.post(f'/api/recordings/{id}/cancel',headers=headers)
    assert wait(id)['status']=='canceled'

def test_silence_does_not_create_bird():
    assert engine.infer_window(np.zeros(144000,dtype='float32')) is None

def test_merge_link_exclude_and_undo(monkeypatch):
    monkeypatch.setattr(engine,'analyze',lambda *a,**k:[event([0.,1.],'Tufted Titmouse')])
    id=upload('merge.wav',wav(7000)).json()['id']
    client.post(f'/api/recordings/{id}/analyze',headers=headers);assert wait(id)['status']=='complete'
    s=client.get('/api/state').json();e=next(x for x in s['events'] if x['recording_id']==id);original=e['bird_id']
    client.post(f'/api/events/{e["id"]}/correct',headers=headers,json={'action':'separate'})
    e2=next(x for x in client.get('/api/state').json()['events'] if x['id']==e['id'])
    separate=e2['bird_id'];assert separate!=original
    assert client.post(f'/api/birds/{separate}/merge',headers=headers,json={'action':'merge','target':original}).status_code==200
    assert next(x for x in client.get('/api/state').json()['events'] if x['id']==e['id'])['bird_id']==original
    assert client.post('/api/undo',headers=headers).status_code==200
    assert next(x for x in client.get('/api/state').json()['events'] if x['id']==e['id'])['bird_id']==separate
    assert client.post(f'/api/events/{e["id"]}/correct',headers=headers,json={'action':'exclude'}).status_code==200
    assert client.post('/api/undo',headers=headers).status_code==200
    assert client.post(f'/api/events/{e["id"]}/correct',headers=headers,json={'action':'link','target':original}).status_code==200
    with app.db() as c:c.execute("UPDATE recordings SET status='canceled' WHERE id=?",(id,))
    # A canceled manual job must not enable full reanalysis and duplicate prior excerpts.
    assert client.post(f'/api/recordings/{id}/analyze',headers=headers).status_code==409
