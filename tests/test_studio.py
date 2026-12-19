import io
import json
import os
import re
import time
from unittest.mock import patch
import pytest
from flask import Flask
from werkzeug.security import generate_password_hash
from studio import init_app, store, jobs
from studio.config import connection, project_dir
from studio.analysis import highlights
from studio.media import captions_ass, crop_expression


@pytest.fixture
def studio(tmp_path, monkeypatch):
    # Same disposable Redis instance as existing tests, separate DB.
    monkeypatch.delenv('STUDIO_REDIS_URL', raising=False)
    monkeypatch.setenv('STUDIO_ENABLED', '1')
    monkeypatch.setenv('STUDIO_SECRET_KEY', 'test-only-secret-key-with-more-than-32-characters')
    monkeypatch.setenv('STUDIO_PASSWORD_HASH', generate_password_hash('test-password'))
    monkeypatch.setenv('STUDIO_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('STUDIO_REDIS_DB', '14')
    monkeypatch.setenv('STUDIO_COOKIE_SECURE', '0')
    monkeypatch.setenv('STUDIO_MIN_FREE_MB', '1')
    monkeypatch.setenv('STUDIO_MAX_UPLOAD_MB', '2')
    connection().flushdb()
    app = Flask('studio-test')
    app.config['TESTING'] = True
    app.config['MAX_CONTENT_LENGTH'] = 1024  # Blueprint must preserve host's limit.
    init_app(app)
    yield app.test_client()
    connection().flushdb()


def signin(client):
    html = client.get('/studio/login').text
    csrf = re.search(r'name="csrf" value="([^"]+)"', html)[1]
    result = client.post('/studio/login', data={'csrf': csrf, 'password': 'test-password'})
    assert result.status_code == 302
    html = client.get('/studio/').text
    return {'X-CSRF-Token': re.search(r'name="csrf" content="([^"]+)"', html)[1]}


def project():
    pid = 'a' * 32
    folder = project_dir(pid)
    folder.mkdir(parents=True)
    (folder/'source').write_bytes(b'fake video')
    p = dict(id=pid, hash='hash', name='test', status='ready', created=time.time(), info={'duration':100},
             transcript={'segments':[{'start':0,'end':20,'text':'Hello world','words':[]}]},
             clips=[dict(id='1',start=0,end=20,title='A title',description='Description',hashtags=['#podcast'],resolution=720,brand='',captions=True,silence=False,tracking=False,crop=.5,revision=1)])
    store.save(p)
    return p


def test_fail_closed_missing_secrets(monkeypatch):
    monkeypatch.setenv('STUDIO_ENABLED','1')
    monkeypatch.delenv('STUDIO_SECRET_KEY', raising=False)
    with pytest.raises(RuntimeError):
        init_app(Flask('missing'))


def test_disabled_does_not_change_routes(monkeypatch):
    monkeypatch.setenv('STUDIO_ENABLED','0')
    app=Flask('disabled'); init_app(app)
    assert app.test_client().get('/studio/').status_code == 404


def test_auth_and_csrf(studio):
    assert studio.get('/studio/api/projects').status_code == 401
    headers=signin(studio)
    assert studio.get('/studio/api/projects').status_code == 200
    assert studio.post('/studio/api/projects').status_code == 403
    assert studio.post('/studio/api/logout',headers=headers,json={}).status_code == 200
    assert studio.get('/studio/api/projects').status_code == 401


def test_login_rate_limit(studio):
    html=studio.get('/studio/login').text
    csrf=re.search(r'name="csrf" value="([^"]+)"',html)[1]
    for _ in range(6):
        assert studio.post('/studio/login',data={'csrf':csrf,'password':'wrong'}).status_code==200
    assert studio.post('/studio/login',data={'csrf':csrf,'password':'wrong'}).status_code==429


def test_upload_dedup_and_host_limit(studio):
    headers=signin(studio)
    with patch('studio.jobs.enqueue') as enqueue:
        one=studio.post('/studio/api/projects',headers=headers,data={'file':(io.BytesIO(b'video'*1024),'podcast.mp4')})
        assert one.status_code==202
        two=studio.post('/studio/api/projects',headers=headers,data={'file':(io.BytesIO(b'video'*1024),'other.mp4')})
        assert two.status_code==200 and two.json['duplicate']
        assert one.json['id']==two.json['id']
        assert enqueue.call_count==1
    assert studio.application.config['MAX_CONTENT_LENGTH']==1024


def test_upload_limit(studio):
    headers=signin(studio)
    response=studio.post('/studio/api/projects',headers=headers,data={'file':(io.BytesIO(b'x'*3*1024**2),'huge.mp4')})
    assert response.status_code==413


@pytest.mark.parametrize('change',[{'start':float('nan')},{'end':200},{'start':20,'end':20},{'resolution':480},{'crop':2},{'tracking':'yes'},{'hashtags':'#wrong'},{'brand':'x'*61}])
def test_invalid_clip_edits(studio,change):
    headers=signin(studio);p=project();clip=dict(p['clips'][0],**change)
    response=studio.post(f'/studio/api/projects/{p["id"]}/clips',headers=headers,json=clip)
    assert response.status_code==400
    assert store.get(p['id'])['clips'][0]['revision']==1


def test_edits_invalidate_preview_and_bundle(studio):
    headers=signin(studio);p=project();p['clips'][0]['preview']={'file':'old.mp4'};p['bundle']=True;store.save(p)
    clip=dict(p['clips'][0],start=2,end=24)
    response=studio.post(f'/studio/api/projects/{p["id"]}/clips',headers=headers,json=clip)
    assert response.status_code==200
    assert not response.json['bundle']
    assert 'preview' not in response.json['clips'][0]
    assert response.json['clips'][0]['revision']==2


def test_export_requires_preview(studio):
    headers=signin(studio);p=project()
    path=f'/studio/api/projects/{p["id"]}/export'
    assert studio.post(path,headers=headers,json={'clips':['1']}).status_code==409
    p['clips'][0]['preview']={'file':'preview.mp4'};store.save(p)
    with patch('studio.jobs.enqueue') as enqueue:
        assert studio.post(path,headers=headers,json={'clips':['1']}).status_code==202
        assert enqueue.call_count==1
        assert studio.post(path,headers=headers,json={'clips':['1']}).status_code==409


def test_only_allowlisted_media_is_served(studio):
    headers=signin(studio);p=project();folder=project_dir(p['id']);(folder/'secret.txt').write_text('secret')
    assert studio.get(f'/studio/media/{p["id"]}/secret.txt').status_code==404
    assert studio.get(f'/studio/media/{p["id"]}/source').status_code==200
    studio.post('/studio/api/logout',headers=headers,json={})
    assert studio.get(f'/studio/media/{p["id"]}/source').status_code==401


def test_edit_transcript_invalidates(studio):
    headers=signin(studio);p=project()
    response=studio.post(f'/studio/api/projects/{p["id"]}/transcript',headers=headers,json={'index':0,'text':'Corrected caption'})
    assert response.status_code==200
    assert store.get(p['id'])['transcript']['segments'][0]['text']=='Corrected caption'


def test_render_cache_ignores_output_links(studio):
    p=project();clip=p['clips'][0]
    key=jobs.cache_key(p,clip,True)
    clip['preview']={'file':'generated.mp4'}
    assert jobs.cache_key(p,clip,True)==key
    clip['brand']='New brand'
    assert jobs.cache_key(p,clip,True)!=key


def test_cleanup_preserves_active_and_expires_idle(studio):
    p=project();p['status']='analyzing';store.save(p)
    with store.db() as c:
        data=dict(p,updated=time.time()-3*86400)
        c.execute('UPDATE projects SET data=? WHERE id=?',(json.dumps(data),p['id']))
    with connection().lock('fvstudio:project:'+p['id'],timeout=60):
        jobs.cleanup()
    assert (project_dir(p['id'])/'source').exists()
    data['status']='ready'
    with store.db() as c:
        c.execute('UPDATE projects SET data=? WHERE id=?',(json.dumps(data),p['id']))
    jobs.cleanup()
    assert store.get(p['id'])['status']=='expired'
    assert not project_dir(p['id']).exists()


def test_highlights_bounded_non_overlapping():
    transcript={'segments':[dict(start=i*10,end=i*10+9,text=f'How can we learn important lessons about creative work and avoid mistakes? Idea {i}.') for i in range(30)]}
    clips=highlights(transcript,300)
    assert len(clips)>1
    assert all(15<=c['end']-c['start']<=90 for c in clips)
    assert all(a['end']<=b['start'] for a,b in zip(clips,clips[1:]))


def test_caption_timestamps_follow_silence_cuts():
    transcript={'segments':[{'start':10,'end':13,'text':'Before','words':[]},{'start':20,'end':23,'text':'After','words':[]}]}
    clip={'start':10,'captions':True,'brand':'{injection}\\pos(0,0)'}
    text=captions_ass(transcript,clip,[(0,5),(10,15)],720,1280)
    assert '0:00:05.00,0:00:08.00' in text
    assert '\\pos(0,0)' not in text
    assert '{\\kf300}After' in text


def test_crop_expression_tracks_and_clamps():
    text=crop_expression([(0,.2),(3,.8)])
    assert 'lt(t\\,3)' in text and 'min(iw-ow' in text


def test_private_headers(studio):
    response=studio.get('/studio/login')
    assert response.headers['Cache-Control']=='no-store'
    assert "frame-ancestors 'none'" in response.headers['Content-Security-Policy']


def test_capacity_is_shared_and_released(studio):
    budget={'available_gb':2,'slots':1}
    with jobs.capacity(budget):
        with pytest.raises(RuntimeError,match='Waiting'):
            with jobs.capacity(budget):
                pass
    with jobs.capacity(budget):
        assert connection().exists('fvstudio:slot:0')
    assert not connection().exists('fvstudio:slot:0')


def test_low_memory_defers_work(studio):
    with pytest.raises(RuntimeError,match='Waiting'):
        with jobs.capacity({'available_gb':.2,'slots':1}):
            pass


def test_failed_admission_updates_project_after_last_retry(studio):
    from types import SimpleNamespace
    p=project();p['status']='queued';store.save(p)
    jobs.failed(SimpleNamespace(args=[p['id']],retries_left=0),None,None,None,None)
    assert store.get(p['id'])['status']=='error'


def test_worker_reuses_identical_render(studio):
    p=project()
    def fake_render(source,transcript,clip,output,budget,preview):
        output.write_bytes(b'encoded')
        return {'duration':20,'width':720,'height':1280}
    with patch('studio.jobs.profile',return_value={'available_gb':2,'slots':1,'threads':1}), patch('studio.media.render',side_effect=fake_render) as render:
        jobs.process(p['id'],'preview',['1'])
        jobs.process(p['id'],'preview',['1'])
        assert render.call_count==1
        assert store.get(p['id'])['clips'][0]['preview']['file'].endswith('.mp4')


def test_nested_media_directory_rejected(studio,monkeypatch,tmp_path):
    monkeypatch.setenv('DOWNLOAD_DIR',str(tmp_path))
    monkeypatch.setenv('STUDIO_DATA_DIR',str(tmp_path/'studio'))
    with pytest.raises(RuntimeError,match='cleanup tree'):
        init_app(Flask('nested'))


def test_transcript_cache_invalidates_when_model_changes(studio):
    p=project();folder=project_dir(p['id'])
    old={'model':'old-model','settings_version':1,'segments':[{'start':0,'end':20,'text':'Old text'}]}
    (folder/'transcript.json').write_text(json.dumps(old))
    new={'model':'new-model','settings_version':1,'segments':[{'start':0,'end':20,'text':'New text'}]}
    budget={'available_gb':2,'slots':1,'threads':1,'model':'new-model'}
    with patch('studio.jobs.profile',return_value=budget), patch('studio.media.probe',return_value={'duration':100}), patch('studio.analysis.transcribe',return_value=new) as transcribe:
        jobs.process(p['id'],'analyze')
        assert transcribe.call_count==1
        assert store.get(p['id'])['transcript']['model']=='new-model'
        jobs.process(p['id'],'analyze')
        assert transcribe.call_count==1


def test_upload_capacity_counts_old_active_projects(studio, monkeypatch):
    monkeypatch.setenv("STUDIO_MAX_PENDING", "1")
    store.save(dict(id="old-active", hash="old", status="analyzing"))
    # Newer inactive projects must never hide an active project from admission.
    with store.db() as conn:
        conn.execute("UPDATE projects SET updated=0 WHERE id='old-active'")
        conn.executemany(
            "INSERT INTO projects VALUES (?, ?, ?, ?)",
            ((f"ready-{i}", f"hash-{i}", float(i + 1), '{"status":"ready"}') for i in range(10_001)),
        )
    assert store.count_with_statuses(jobs.BUSY) == 1
    response = studio.post(
        "/studio/api/projects",
        headers=signin(studio),
        data={"file": (io.BytesIO(b"unused fixture"), "sample.mp4")},
    )
    assert response.status_code == 429
    assert "queue is full" in response.json["error"]


def test_reviewed_srt_preserves_timing_and_invalidates_previews(studio):
    from studio.media import captions_ass

    p = project()
    p["clips"][0].update(preview={"file": "preview.mp4"}, export={"file": "export.mp4"})
    store.save(p)
    route = f"/studio/api/projects/{p['id']}/transcript/import"
    headers = signin(studio)
    response = studio.post(route, headers=headers, json={
        "srt": "1\r\n00:00:02,100 --> 00:00:03,250\r\nHost: Hello\r\nGuest: Good evening"
    })
    assert response.status_code == 200 and response.json["cues"] == 1
    saved = store.get(p["id"])
    assert saved["transcript_edited"]
    assert "preview" not in saved["clips"][0] and "export" not in saved["clips"][0]
    ass = captions_ass(saved["transcript"], saved["clips"][0], [(0, 10)], 720, 1280)
    assert r"Host: Hello\NGuest: Good evening" in ass
    assert "0:00:02.10,0:00:03.25" in ass
    invalid = studio.post(route, headers=headers, json={
        "srt": "00:00:01,000 --> 00:00:02,000\nOne\n\n"
               "00:00:01,500 --> 00:00:03,500\nTwo"
    })
    assert invalid.status_code == 400
    assert store.get(p["id"])["transcript"] == saved["transcript"]
