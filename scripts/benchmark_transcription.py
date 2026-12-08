#!/usr/bin/env python3
"""Compare local Faster-Whisper decoding settings using smoke-test synthetic speech.
This is a settings comparison, NOT a benchmark of the old openai-whisper CLI.
"""
import json
import statistics
import tempfile
import time
from pathlib import Path
import numpy as np
from faster_whisper import WhisperModel
from studio.media import run
from studio.resources import profile

source_folder=Path(json.loads(Path('docs/smoke-result.json').read_text())['folder'])
source=source_folder/'projects'/('b'*32)/'source'
budget=profile()
model=WhisperModel('tiny.en',device='cpu',compute_type='int8',cpu_threads=budget['threads'],num_workers=1)
with tempfile.TemporaryDirectory() as temp:
    path=Path(temp)/'audio.f32'
    run(['ffmpeg','-y','-v','error','-i',str(source),'-vn','-ac','1','-ar','16000','-f','f32le',str(path)])
    audio=np.fromfile(path,dtype='float32')
    # Warm model kernels before either timed configuration.
    segments,_=model.transcribe(audio[:16000*5],beam_size=1)
    list(segments)
    report={'model':'tiny.en','device':'cpu','compute_type':'int8','threads':budget['threads'],
            'source_seconds':len(audio)/16000,'runs':3,'results':{},
            'scope':'Synthetic speech; cached weights and warmed model. Configuration comparison only; not old Whisper CLI or Contabo. Accuracy needs real podcast evaluation.'}
    for label,options in [('reference_beam5_no_vad',dict(beam_size=5,vad_filter=False,condition_on_previous_text=True)),
                          ('optimized_beam1_vad',dict(beam_size=1,vad_filter=True,condition_on_previous_text=False))]:
        elapsed=[]
        for _ in range(3):
            start=time.monotonic()
            segments,_=model.transcribe(audio,word_timestamps=True,**options)
            texts=[s.text for s in segments]
            elapsed.append(round(time.monotonic()-start,3))
        report['results'][label]={'seconds':elapsed,'median':statistics.median(elapsed),'text':' '.join(texts)}
    Path('docs/transcription-benchmark.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({k:v for k,v in report.items() if k!='results'},indent=2))
    for label,values in report['results'].items():
        print(label,values['median'])
