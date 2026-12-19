#!/usr/bin/env python3
"""Exercise actual silence removal, caption remapping and a single encode."""
import tempfile
from pathlib import Path
from studio.media import run, speech_intervals, render, probe
with tempfile.TemporaryDirectory() as directory:
    folder=Path(directory)
    source=folder/'source.mp4'
    run(['ffmpeg','-y','-v','error','-f','lavfi','-i','color=c=teal:size=320x180:rate=30:duration=30',
         '-f','lavfi','-i','sine=frequency=440:duration=30','-af',"volume=0:enable='between(t,10,15)'",
         '-c:v','libx264','-preset','ultrafast','-threads','1','-c:a','aac',str(source)])
    intervals=speech_intervals(source,0,30,True)
    assert len(intervals)==2,intervals
    duration=sum(b-a for a,b in intervals)
    assert 24<duration<26,duration
    clip=dict(start=0,end=30,resolution=720,captions=True,silence=True,tracking=False,crop=.5,brand='FastVideos')
    transcript=dict(segments=[dict(start=2,end=5,text='Before the silence',words=[]),dict(start=20,end=23,text='After the silence',words=[])])
    render(source,transcript,clip,folder/'out.mp4',dict(threads=2,preset='veryfast'))
    info=probe(folder/'out.mp4')
    assert abs(info['duration']-duration)<.15,(info,duration)
    assert info['width']==720 and info['height']==1280
    print('PASS:',intervals,'rendered duration:',info['duration'],'seconds; synchronized concat and captions.')
