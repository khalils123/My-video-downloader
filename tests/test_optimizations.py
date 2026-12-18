import time


def test_cleanup_does_not_remove_active_job(app_module):
    m=app_module
    m.create_job('active',id='active',status='converting',created=time.time()-999999)
    m.create_job('finished',id='finished',status='done',created=time.time()-999999)
    m.cleanup_once()
    assert m.get_job_dict('active')
    assert m.get_job_dict('finished') is None


def test_untrusted_forwarded_ip_ignored(app_module,monkeypatch):
    monkeypatch.delenv('TRUST_PROXY_HEADERS',raising=False)
    with app_module.app.test_request_context('/',headers={'X-Real-IP':'1.2.3.4'}):
        assert app_module.client_ip() != '1.2.3.4'


def test_long_job_gets_full_retention_after_finishing(app_module):
    m=app_module
    m.create_job('long',id='long',status='converting',created=time.time()-999999)
    m.RedisJob('long')['status']='done'
    m.cleanup_once()
    assert m.get_job_dict('long')


def test_preview_metadata_reuses_short_cache(app_module,client):
    import json
    from unittest.mock import patch
    from types import SimpleNamespace
    with patch.object(app_module,'is_safe_url',return_value=True), patch.object(app_module.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=json.dumps({'title':'Cached preview','duration':60}))) as run:
        one=client.post('/api/preview',json={'url':'https://example.com/video'})
        two=client.post('/api/preview',json={'url':'https://example.com/video'})
        assert one.status_code==two.status_code==200
        assert one.json==two.json
        assert run.call_count==1


def test_proxy_trust_only_accepts_configured_peers(app_module, monkeypatch):
    monkeypatch.setenv('TRUST_PROXY_HEADERS', '1')
    monkeypatch.delenv('TRUSTED_PROXY_CIDRS', raising=False)
    with app_module.app.test_request_context('/', headers={'X-Real-IP': '1.2.3.4'}, environ_overrides={'REMOTE_ADDR': '203.0.113.10'}):
        assert app_module.client_ip() == '203.0.113.10'
    with app_module.app.test_request_context('/', headers={'X-Real-IP': '1.2.3.4'}, environ_overrides={'REMOTE_ADDR': '127.0.0.1'}):
        assert app_module.client_ip() == '1.2.3.4'
    with app_module.app.test_request_context('/', headers={'X-Real-IP': 'different-bucket-every-request'}, environ_overrides={'REMOTE_ADDR': '127.0.0.1'}):
        assert app_module.client_ip() == '127.0.0.1'


def test_invalid_proxy_network_fails_closed(app_module, monkeypatch):
    monkeypatch.setenv('TRUST_PROXY_HEADERS', '1')
    monkeypatch.setenv('TRUSTED_PROXY_CIDRS', 'not-a-network')
    with app_module.app.test_request_context('/', headers={'X-Real-IP': '1.2.3.4'}, environ_overrides={'REMOTE_ADDR': '127.0.0.1'}):
        assert app_module.client_ip() == '127.0.0.1'
