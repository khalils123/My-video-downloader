import io
import json
import socket
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from test_studio import studio, signin, project
from studio import jobs, store
from studio.timing import seconds, dimensions
from studio.analysis import highlights, sentences
from security import public_url, contained, csv_cell
from egress import connect_public


@pytest.mark.parametrize(
    "value,expected", [("01:02:03.456", 3723.456), ("00:00:00.033", 0.033), ("12.5", 12.5)]
)
def test_timestamp(value, expected):
    assert seconds(value) == expected


@pytest.mark.parametrize(
    "value", ["00:60:00.000", "00:00:99.000", "01:00", "nan", "-1", True, "00:00:00.1234"]
)
def test_invalid_timestamp(value):
    with pytest.raises((ValueError, TypeError)):
        seconds(value)


@pytest.mark.parametrize(
    "aspect,expected",
    [
        ("9:16", (720, 1280)),
        ("16:9", (1280, 720)),
        ("1:1", (720, 720)),
        ("4:5", (720, 900)),
        ("source", (1920, 1080)),
    ],
)
def test_aspects(aspect, expected):
    assert (
        dimensions({"width": 1920, "height": 1080}, {"aspect": aspect, "resolution": 720})
        == expected
    )


def test_timestamp_edit_and_other_preview_retained(studio):
    headers = signin(studio)
    p = project()
    p["clips"].append(dict(p["clips"][0], id="2", preview={"file": "other.mp4"}))
    store.save(p)
    clip = dict(p["clips"][0], start="00:00:01.033", end="00:00:04.067", aspect="4:5")
    result = studio.post(f'/studio/api/projects/{p["id"]}/clips', headers=headers, json=clip)
    assert result.status_code == 200, result.json
    assert result.json["clips"][0]["start"] == 1.033
    assert result.json["clips"][1]["preview"]["file"] == "other.mp4"


def test_manual_upload_inspects_without_whisper(studio):
    headers = signin(studio)
    with patch("studio.jobs.enqueue") as enqueue:
        result = studio.post(
            "/studio/api/projects",
            headers=headers,
            data={"mode": "manual", "file": (io.BytesIO(b"video"), "x.mp4")},
        )
    assert result.status_code == 202
    assert enqueue.call_args.args[1] == "inspect"


def test_retry_export_does_not_reanalyze(studio):
    headers = signin(studio)
    p = project()
    p.update(status="error", last_action="export", last_clips=["1"])
    store.save(p)
    with patch("studio.jobs.enqueue") as enqueue:
        result = studio.post(f'/studio/api/projects/{p["id"]}/retry', headers=headers, json={})
    assert result.status_code == 202
    assert enqueue.call_args.args[1:3] == ("export", ["1"])


def test_stale_task_does_not_modify_project(studio):
    p = project()
    p["task_token"] = "new"
    store.save(p)
    with patch("studio.jobs.profile", return_value={"slots": 1, "available_gb": 2}), patch(
        "studio.media.probe"
    ) as probe:
        jobs.process(p["id"], "analyze", token="old")
        probe.assert_not_called()
    assert store.get(p["id"])["status"] == "ready"


def test_lossless_rejects_effects(studio):
    headers = signin(studio)
    p = project()
    result = studio.post(
        f'/studio/api/projects/{p["id"]}/clips',
        headers=headers,
        json=dict(p["clips"][0], mode="lossless"),
    )
    assert result.status_code == 400


def test_sentence_preferences():
    t = {
        "segments": [
            {
                "start": i * 5,
                "end": i * 5 + 4,
                "text": ("Business growth matters." if i % 2 else "Cooking matters."),
            }
            for i in range(20)
        ]
    }
    clips = highlights(t, 100, min_seconds=10, max_seconds=20, topic="business", count=3)
    assert clips and len(clips) <= 3
    assert all(10 <= c["end"] - c["start"] <= 20 and "Business" in c["description"] for c in clips)
    assert all(s["complete"] for s in sentences(t))


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1",
        "http://[::1]",
        "http://example.com@127.0.0.1",
        "file:///etc/passwd",
        "http://example.com:22",
        "http://example.com\\@127.0.0.1",
    ],
)
def test_unsafe_url(url):
    assert not public_url(url)


def test_mixed_dns_rejected():
    addresses = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
    ]
    with patch("socket.getaddrinfo", return_value=addresses):
        with pytest.raises(ValueError):
            connect_public("mixed.example", 443)


def test_path_boundary_and_symlink(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    sibling = tmp_path / "data-secret"
    sibling.mkdir()
    (root / "escape").symlink_to(sibling, target_is_directory=True)
    assert not contained(sibling / "file", root)
    assert not contained(root / "escape" / "file", root)
    assert csv_cell("=1+2") == "'=1+2"


def test_download_ownership_and_origin(app_module, client):
    with patch.object(app_module, "is_safe_url", return_value=True):
        result = client.post("/api/jobs", json={"urls": ["https://example.com/a"]})
    jid = result.json["created"][0]
    other = app_module.app.test_client()
    assert other.get("/api/jobs").json["jobs"] == []
    assert other.post("/api/jobs/" + jid + "/delete").status_code == 404
    assert client.post("/api/jobs/" + jid + "/delete").status_code == 409
    assert (
        client.post("/api/jobs", headers={"Origin": "https://evil.example"}, json={}).status_code
        == 403
    )


@pytest.mark.parametrize("body", [[], ["a"], {"urls": {}}, {"urls": [None]}])
def test_bad_legacy_json(app_module, client, body):
    response = client.post("/api/jobs", json=body)
    assert response.status_code == 400


def test_expired_project_can_be_deleted(studio):
    headers = signin(studio)
    p = project()
    p["status"] = "expired"
    store.save(p)
    assert (
        studio.post(f'/studio/api/projects/{p["id"]}/delete', headers=headers, json={}).status_code
        == 200
    )


def test_queue_failure_reports_error(studio):
    headers = signin(studio)
    p = project()
    from redis.exceptions import ConnectionError

    with patch("studio.jobs.enqueue", side_effect=ConnectionError("offline")):
        result = studio.post(
            f'/studio/api/projects/{p["id"]}/preview', headers=headers, json={"clips": ["1"]}
        )
    assert result.status_code == 503
    assert store.get(p["id"])["status"] == "ready"


def test_proxy_transport_and_redirect_guard():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import requests
    import egress

    seen = []

    class Backend(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            seen.append(self.path)
            assert "Proxy-Authorization" not in self.headers
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1/private")
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"permitted media")

    backend = ThreadingHTTPServer(("127.0.0.1", 0), Backend)
    threading.Thread(target=backend.serve_forever, daemon=True).start()
    original = egress.connect_public

    def transport(host, port, upstream=None):
        if host == "fixture.example":
            return socket.create_connection(backend.server_address, timeout=5)
        return original(host, port)

    session = requests.Session()
    session.trust_env = False
    proxies = {"http": egress.proxy_url(), "https": egress.proxy_url()}
    try:
        with patch("egress.connect_public", side_effect=transport):
            assert (
                session.get("http://fixture.example/ok", proxies=proxies, timeout=5).content
                == b"permitted media"
            )
            with pytest.raises(requests.RequestException):
                session.get("http://fixture.example/redirect", proxies=proxies, timeout=5)
        assert seen == ["/ok", "/redirect"]
    finally:
        backend.shutdown()
        backend.server_close()
        session.close()


def test_incomplete_site_auth_fails_closed(app_module, client):
    app_module.SITE_USER = "operator"
    app_module.SITE_PASSWORD = ""
    assert client.get("/").status_code == 503


def test_process_timeout_kills_child_group(tmp_path):
    import os, sys
    from studio.media import run

    pidfile = tmp_path / "pid"
    script = (
        "import subprocess,time,pathlib; p=subprocess.Popen(['sleep','30']); pathlib.Path("
        + repr(str(pidfile))
        + ").write_text(str(p.pid)); time.sleep(30)"
    )
    with pytest.raises(subprocess.TimeoutExpired):
        run([sys.executable, "-c", script], timeout=1)
    pid = int(pidfile.read_text())
    for _ in range(30):
        stat = Path(f"/proc/{pid}/stat")
        if not stat.exists() or stat.read_text().split()[2] == "Z":
            break
        time.sleep(0.05)
    else:
        pytest.fail("Child survived processing timeout")


def test_preview_is_final_compressed_720_encode(studio):
    p = project()
    assert jobs.cache_key(p, p["clips"][0], True) == jobs.cache_key(p, p["clips"][0], False)
    p["clips"][0]["resolution"] = 1080
    assert jobs.cache_key(p, p["clips"][0], True) != jobs.cache_key(p, p["clips"][0], False)


def test_status_does_not_transfer_transcript(studio):
    signin(studio)
    p = project()
    response = studio.get(f'/studio/api/projects/{p["id"]}/status')
    assert response.status_code == 200
    assert "transcript" not in response.json and "clips" not in response.json


def test_upstream_receives_pinned_public_address():
    import egress

    addresses = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))]
    with patch("socket.getaddrinfo", return_value=addresses), patch(
        "egress.upstream_tunnel", return_value="socket"
    ) as tunnel:
        assert egress.connect_public("example.test", 443, "http://proxy.test") == "socket"
        tunnel.assert_called_once_with("http://proxy.test", "1.1.1.1", 443)


def test_partial_bframe_copy_requires_precise():
    from studio.media import lossless

    clip = dict(
        start=1, end=3, aspect="source", captions=False, silence=False, tracking=False, brand=""
    )
    with pytest.raises(ValueError, match="B-frames"):
        lossless(
            "unused",
            clip,
            "unused",
            {"duration": 10, "codec": "h264", "audio_codec": "aac", "has_b_frames": 2},
        )


def test_concurrent_render_submission_is_serialized(studio):
    from concurrent.futures import ThreadPoolExecutor
    import threading

    headers = signin(studio)
    p = project()
    cookie = studio.get_cookie("fvstudio_session", path="/studio")
    other = studio.application.test_client()
    other.set_cookie("fvstudio_session", cookie.value, path="/studio")
    entered, release = threading.Event(), threading.Event()

    def enqueue(*args):
        entered.set()
        release.wait(3)

    with patch("studio.jobs.enqueue", side_effect=enqueue), ThreadPoolExecutor(
        max_workers=1
    ) as pool:
        first = pool.submit(
            studio.post,
            f'/studio/api/projects/{p["id"]}/preview',
            headers=headers,
            json={"clips": ["1"]},
        )
        assert entered.wait(2)
        try:
            second = other.post(
                f'/studio/api/projects/{p["id"]}/preview', headers=headers, json={"clips": ["1"]}
            )
            assert second.status_code == 409
        finally:
            release.set()
        assert first.result().status_code == 202


def test_https_origin_behind_tls_proxy(app_module, client, monkeypatch):
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://fastvideosdownloader.com")
    assert (
        client.post(
            "/api/jobs", headers={"Origin": "https://fastvideosdownloader.com"}, json={"urls": []}
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/jobs", headers={"Origin": "http://fastvideosdownloader.com"}, json={"urls": []}
        ).status_code
        == 403
    )


def test_shared_authenticated_workspace_owner(app_module, client):
    app_module.SITE_USER = "team"
    app_module.SITE_PASSWORD = "secret"
    with patch.object(app_module, "is_safe_url", return_value=True):
        result = client.post(
            "/api/jobs", auth=("team", "secret"), json={"urls": ["https://example.com/test"]}
        )
    jid = result.json["created"][0]
    assert app_module.get_job_dict(jid)["owner"] == ""
    assert any(
        p["id"] == jid for p in client.get("/api/jobs", auth=("team", "secret")).json["jobs"]
    )


def test_long_tracking_expression_stays_bounded(monkeypatch, tmp_path):
    import sys
    from studio import media
    from studio.media import track_faces, crop_expression

    class Frame:
        shape = (360, 640, 3)

    cap = SimpleNamespace(
        set=lambda *_: None,
        get=lambda *_: 30,
        read=lambda: (True, Frame()),
        grab=lambda: True,
        release=lambda: None,
    )
    fake = SimpleNamespace(
        setNumThreads=lambda *_: None,
        data=SimpleNamespace(haarcascades=""),
        CascadeClassifier=lambda *_: SimpleNamespace(detectMultiScale=lambda *a, **kw: []),
        VideoCapture=lambda *_: cap,
        CAP_FFMPEG=0,
        COLOR_BGR2GRAY=2,
        resize=lambda *a, **kw: Frame(),
        cvtColor=lambda *a: Frame(),
    )
    monkeypatch.setitem(sys.modules, "cv2", fake)
    with patch.object(media, "run") as sample_frames:
        points = track_faces(tmp_path / "synthetic", 0, 600)
    sample_frames.assert_called_once()
    cmd = sample_frames.call_args.args[0]
    assert cmd[cmd.index("-vf") + 1].startswith("fps=2,")
    assert cmd[cmd.index("-t") + 1] == "600"
    assert 1 <= len(points) <= 40
    assert len(crop_expression(points)) < 2000
