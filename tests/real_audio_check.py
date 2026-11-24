"""Explicit integration check using public audio, not an identity accuracy benchmark."""
import os,tempfile,sys,time,json,subprocess
from pathlib import Path
os.environ['BIRD_TRACKER_DATA']=tempfile.mkdtemp(prefix='bird-real-check-')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app
from fastapi.testclient import TestClient
c=TestClient(app.app);h={'X-Tracker-Token':app.TOKEN}
source=app.ROOT/'examples/soundscape.wav'
results=[]
for ext in ['wav','m4a','mp3']:
    path=app.DATA/f'test.{ext}'
    subprocess.run([app.imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-i',str(source),'-t','12','-af', 'volume=0.7' if ext=='m4a' else 'volume=1.0','-y',str(path)],check=True)
    r=c.post('/api/import',headers=h,files={'file':(f'example.{ext}',path.read_bytes())},data={'recorded':'2026-11-01' if ext=='wav' else '2026-11-02'})
    assert r.status_code==200,r.text
    id=r.json()['id'];c.post(f'/api/recordings/{id}/analyze',headers=h)
    for i in range(300):
        s=c.get('/api/state').json();rec=next(x for x in s['recordings'] if x['id']==id)
        if rec['status'] not in ['queued','analyzing']:break
        time.sleep(.1)
    assert rec['status']=='complete',rec
    ev=[e for e in s['events'] if e['recording_id']==id]
    assert any(e['species']=='Black-capped Chickadee' for e in ev),ev
    results.append({'format':ext,'excerpts':len(ev),'states':[e['state'] for e in ev],'species':[e['species'] for e in ev]})
assert any(e['state']=='possible_repeat' for e in s['events'] if e['recording_id']!=s['recordings'][-1]['id'])
# Source hash, invalid IDs, exports, persisted collection and media.
assert c.get('/api/events/not-an-id/audio').status_code==404
assert c.get('/api/recordings/'+id+'/audio',headers={'Range':'bytes=0-99'}).status_code==206
assert c.get('/api/export').status_code==200
print(json.dumps({'result':'passed','data':str(app.DATA),'checks':results},indent=2))
(app.ROOT/'examples/real-audio-check.json').write_text(json.dumps(results,indent=2))
