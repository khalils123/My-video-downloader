#!/usr/bin/env python3
"""Opt-in real FFmpeg + Faster-Whisper + RQ smoke test. Uses Redis DB 13.
Set REDIS_PORT to a disposable Redis instance. Never run against production Redis.
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path
import subprocess

if os.getenv('ALLOW_DISPOSABLE_REDIS') != '1':
    raise SystemExit('Set ALLOW_DISPOSABLE_REDIS=1 only for an isolated test Redis.')
os.environ.pop('STUDIO_REDIS_URL', None)
os.environ['STUDIO_REDIS_DB']='13'
os.environ['STUDIO_WHISPER_MODEL']='tiny.en'
os.environ['STUDIO_DEVICE']='cpu'
os.environ['STUDIO_MAX_CONCURRENT']='1'
os.environ['STUDIO_MIN_FREE_MB']='512'
folder=Path(tempfile.mkdtemp(prefix='fv-real-smoke-'))
os.environ['STUDIO_DATA_DIR']=str(folder)
from studio import jobs, store
from studio.config import connection, project_dir
from studio.media import run, probe
connection().flushdb()
pid='b'*32
project_dir(pid).mkdir(parents=True)
source=project_dir(pid)/'source'
speech=folder/'speech.txt'
speech.write_text(('Why do great conversations matter? Here is what I learned about building a creative business. '
                   'The biggest mistake is waiting for perfect conditions. Start with one small idea and test it today. '
                   'When you listen carefully to your audience, you discover problems worth solving. '
                   'Every week choose a useful lesson and share it clearly. That is how you make consistent progress. ')*3)
# Flite is needed only for fixture speech, not for any release media operation.
speech_audio = folder / 'speech.wav'
speech_ffmpeg = os.getenv('STUDIO_SMOKE_SPEECH_FFMPEG', 'ffmpeg')
run([speech_ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
     '-i', f'flite=textfile={speech}:voice=slt', str(speech_audio)])
run(['ffmpeg','-y','-hide_banner','-loglevel','error','-f','lavfi','-i','color=c=0x183c42:size=640x360:rate=30',
     '-i',str(speech_audio),'-shortest','-c:v','libx264','-preset','ultrafast',
     '-threads','2','-c:a','aac','-f','mp4',str(source)])
store.save(dict(id=pid,hash='synthetic-smoke',name='Synthetic spoken podcast',status='queued',created=time.time(),clips=[],progress=0))
def execute(action,ids=None):
    jobs.enqueue(pid,action,ids)
    subprocess.run([sys.executable,'-c','from rq import Worker; from studio.jobs import queue; from studio.config import connection; Worker([queue()], connection=connection()).work(burst=True, with_scheduler=True)'],check=True)
    p=store.get(pid)
    if p['status']=='error':
        raise RuntimeError(p['error'])
    return p
started=time.monotonic()
p=execute('analyze')
assert len(p['clips'])>=1, p
p['clips']=p['clips'][:1]
clip=p['clips'][0]
clip.update(end=clip['start']+20,brand='FastVideos Studio',resolution=720,tracking=True,silence=True)
store.save(p)
p=execute('preview',['1'])
assert p['clips'][0].get('preview'),p
p=execute('export',['1'])
assert (project_dir(pid)/'reels.zip').is_file()
result720=probe(project_dir(pid)/p['clips'][0]['export']['file'])
p['clips'][0]['resolution']=1080
p['clips'][0]['revision']+=1
store.save(p)
p=execute('export',['1'])
result1080=probe(project_dir(pid)/p['clips'][0]['export']['file'])
assert (result720['width'],result720['height'])==(720,1280)
assert (result1080['width'],result1080['height'])==(1080,1920)
report=dict(folder=str(folder),source=probe(source),transcript_segments=len(p['transcript']['segments']),
            language=p['transcript']['language'],whisper_model='tiny.en',analysis_seconds=p['analysis_seconds'],
            outputs=[result720,result1080],total_seconds=round(time.monotonic()-started,2),
            limitations='Synthetic speech and static background; no real-speaker accuracy or GPU validation.')
Path('docs/smoke-result.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
