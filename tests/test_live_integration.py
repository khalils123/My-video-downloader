"""Regression coverage for the deployed routes and their RQ integration."""

import io
import shutil
import time

import pytest
from rq import SimpleWorker

import media_tools
from studio.media import probe, run


@pytest.fixture
def media(app_module, tmp_path, monkeypatch):
    monkeypatch.setattr(media_tools, "ROOT", tmp_path / "media")
    monkeypatch.setattr(media_tools, "LIMIT", 2 * 1024**2)
    monkeypatch.delenv("MEDIA_TOOLS_REQUIRE_AUTH", raising=False)
    return app_module


def upload(client, payload, *, filename="video.mp4", **options):
    return client.post(
        "/tools/api/process",
        data={"file": (io.BytesIO(payload), filename), **options},
    )


def test_deployed_ui_and_seo(client):
    home = client.get("/")
    assert home.status_code == 200
    assert b'isAppleMobileForSave' in home.data
    assert b'href="/tools/"' in home.data
    assert b'id="smartauto"' in home.data
    for route in ("/video-compressor/", "/video-converter/", "/video-editor/"):
        page = client.get(route)
        assert page.status_code == 200
        assert b'href="/tools/"' in page.data
        assert "Set-Cookie" not in page.headers
    assert b"/video-editor/" in client.get("/sitemap.xml").data
    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert b"Disallow: /tools/api/" in robots.data
    assert b"/tools/api/process" in client.get("/tools/").data


def test_media_policy_and_capacity(media, client, monkeypatch):
    monkeypatch.setenv("MEDIA_TOOLS_REQUIRE_AUTH", "1")
    monkeypatch.delenv("MEDIA_TOOLS_PASSWORD", raising=False)
    assert client.get("/tools/").status_code == 503
    monkeypatch.setenv("MEDIA_TOOLS_PASSWORD", "test-only-password")
    assert client.get("/tools/").status_code == 401
    assert client.get("/tools/", auth=("media", "test-only-password")).status_code == 200
    monkeypatch.delenv("MEDIA_TOOLS_REQUIRE_AUTH")
    assert client.post("/tools/api/process", headers={"Origin": "https://example.net"}).status_code == 403
    assert upload(client, b"x", operation="unsupported").status_code == 400
    assert upload(client, b"x" * (3 * 1024**2 + 1)).status_code == 413
    monkeypatch.setenv("MAX_PENDING_DOWNLOADS", "0")
    assert upload(client, b"x").status_code == 429


def test_media_rejects_symlinks_and_expires_completed_tasks(media, client, tmp_path):
    task_dir = media_tools.ROOT / ("a" * 32)
    task_dir.mkdir(parents=True)
    secret = tmp_path / "private.mp4"
    secret.write_bytes(b"private")
    (task_dir / "output.mp4").symlink_to(secret)
    media_tools._state(task_dir, status="done", filename="output.mp4")
    assert client.get(f"/tools/api/file/{task_dir.name}").status_code == 404
    assert client.get("/tools/api/status/not-a-task").status_code == 404
    other = media_tools.ROOT / ("b" * 32)
    other.symlink_to(task_dir, target_is_directory=True)
    assert client.get(f"/tools/api/status/{other.name}").status_code == 404
    media_tools.cleanup_old(now=time.time() + media_tools.LIFETIME + 5)
    assert not task_dir.exists()
    assert secret.read_bytes() == b"private"


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")
def test_media_rq_roundtrip(media, client, tmp_path):
    source = tmp_path / "fixture.mp4"
    run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=15:d=2",
         "-c:v", "libx264", "-threads", "1", str(source)])
    good = upload(client, source.read_bytes(), operation="compress")
    bad = upload(client, b"invalid media")
    assert good.status_code == 202
    assert bad.status_code == 400
    assert bad.json["error"] == "File is not recognized as playable media"
    assert media.job_queue.count == 1

    worker = SimpleWorker([media.job_queue], connection=media.rq_redis_conn)
    worker.work(burst=True, logging_level="WARNING")

    good_id = good.json["id"]
    response = client.get(f"/tools/api/status/{good_id}")
    assert response.json["status"] == "done", response.json
    assert response.headers["Cache-Control"] == "private, no-store"
    with client.get(response.json["download"], headers={"Range": "bytes=0-31"}) as partial:
        assert partial.status_code == 206
        assert len(partial.data) == 32
    with client.get(response.json["download"]) as download:
        assert download.status_code == 200
        assert len(download.data) == response.json["size"]
    output = media_tools.ROOT / good_id / "output.mp4"
    assert probe(output)["duration"] == pytest.approx(2, abs=0.1)


def test_media_queue_error_does_not_leave_upload(media, client, monkeypatch, tmp_path):
    source = tmp_path / "fixture.mp4"
    source.write_bytes(b"fixture")
    monkeypatch.setattr(media_tools, "_probe", lambda path: ["video"])

    def disconnected(*args, **kwargs):
        from redis.exceptions import ConnectionError

        raise ConnectionError("isolated queue failure")

    monkeypatch.setattr(media.job_queue, "enqueue", disconnected)
    response = upload(client, source.read_bytes())
    assert response.status_code == 503
    assert list(media_tools.ROOT.iterdir()) == []


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")
@pytest.mark.parametrize("moving", [False, True])
def test_watermark_processing_keeps_audio_and_duration(tmp_path, moving):
    pytest.importorskip("cv2")
    from smart_watermark_remover import clean_video

    source = tmp_path / "fixture.mp4"
    run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=15:d=2",
         "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264", "-threads", "1",
         "-c:a", "aac", str(source)])
    result = clean_video(source, tmp_path / "clean", (8, 8, 40, 25), False, moving, 23)
    info = probe(result)
    assert info["audio"] is True
    assert info["duration"] == pytest.approx(2, abs=0.1)
    assert (info["width"], info["height"]) == (320, 180)


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")
def test_studio_precise_render_with_variable_frame_rate_and_rotation(tmp_path):
    import json

    from studio.media import render

    source = tmp_path / "source.mp4"
    run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=3",
         "-vf", "select='if(lt(t,1),not(mod(n,2)),not(mod(n,3)))'",
         "-fps_mode", "vfr", "-c:v", "libx264", "-threads", "1", str(source)])
    rotated = tmp_path / "rotated.mp4"
    run(["ffmpeg", "-v", "error", "-display_rotation:v:0", "90", "-i",
         str(source), "-c", "copy", str(rotated)])
    assert (probe(rotated)["width"], probe(rotated)["height"]) == (90, 160)
    target = tmp_path / "output.mp4"
    clip = dict(start=0.5, end=2.5, aspect="source", quality="original",
                mode="precise", captions=False, silence=False, tracking=False,
                brand="", resolution=720, crop=0.5)
    render(rotated, {"segments": []}, clip, target, {"threads": 1, "preset": "veryfast"})
    rendered = probe(target)
    assert (rendered["width"], rendered["height"]) == (90, 160)
    assert rendered["duration"] == pytest.approx(2, abs=0.15)
    result = run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_frames",
                  "-show_entries", "frame=best_effort_timestamp_time", "-of", "json", str(target)])
    stamps = [float(frame["best_effort_timestamp_time"]) for frame in json.loads(result.stdout)["frames"]]
    intervals = {round(b - a, 3) for a, b in zip(stamps, stamps[1:])}
    assert {0.067, 0.1} <= intervals


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")
@pytest.mark.parametrize(("operation", "options", "name"), [
    ("edit", {"start": "0", "duration": "1", "rotate": "90", "speed": "2"}, "output.mp4"),
    ("convert", {}, "output.mp4"),
    ("convert", {"format": "webm"}, "output.webm"),
    ("convert", {"format": "mp3"}, "output.mp3"),
    ("enhance", {}, "output.mp4"),
    ("denoise", {}, "output.wav"),
    ("thumbnail", {"start": "1"}, "thumbnail.jpg"),
    ("gif", {"duration": "1"}, "output.gif"),
])
def test_live_media_operations(media, client, tmp_path, operation, options, name):
    source = tmp_path / "fixture.mp4"
    run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=15:d=2",
         "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264", "-threads", "1",
         "-c:a", "aac", str(source)])
    response = upload(client, source.read_bytes(), operation=operation, **options)
    assert response.status_code == 202, response.json
    SimpleWorker([media.job_queue], connection=media.rq_redis_conn).work(
        burst=True, logging_level="WARNING"
    )
    status = client.get(f"/tools/api/status/{response.json['id']}").json
    assert status["status"] == "done", status
    assert status["filename"] == name
    with client.get(status["download"]) as download:
        assert download.status_code == 200 and len(download.data) == status["size"]
    if operation == "edit":
        info = probe(media_tools.ROOT / response.json["id"] / name)
        assert (info["width"], info["height"]) == (90, 160)
        assert 0.4 <= info["duration"] <= 0.65


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")
def test_metadata_cli_preserves_video_packets(tmp_path):
    import json
    from pathlib import Path
    import sys

    source = tmp_path / "source.mp4"
    run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=15:d=1",
         "-metadata", "title=private fixture", "-c:v", "libx264", "-threads", "1", str(source)])
    cli = Path(__file__).resolve().parents[1] / "metadata_remover.pyo"
    run([sys.executable, str(cli), str(source)])
    target = tmp_path / "source_clean.mp4"

    def inspect(path):
        result = run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_packets",
                      "-show_data_hash", "sha256", "-show_entries",
                      "packet=data_hash:format_tags=title", "-of", "json", str(path)])
        return json.loads(result.stdout)

    original, clean = inspect(source), inspect(target)
    assert original["format"]["tags"]["title"] == "private fixture"
    assert "title" not in clean["format"].get("tags", {})
    assert clean["packets"] == original["packets"]


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")
@pytest.mark.parametrize(("extension", "codec_args", "operation"), [
    ("webm", ["-c:v", "libvpx-vp9", "-c:a", "libopus"], "compress"),
    ("wav", ["-vn", "-c:a", "pcm_s16le"], "denoise"),
])
def test_media_accepts_non_mov_demuxers(media, client, tmp_path, extension, codec_args, operation):
    source = tmp_path / f"source.{extension}"
    run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=15:d=1",
         "-f", "lavfi", "-i", "sine=d=1", "-threads", "1", *codec_args, str(source)])
    response = upload(client, source.read_bytes(), filename=source.name, operation=operation)
    assert response.status_code == 202, response.json
    SimpleWorker([media.job_queue], connection=media.rq_redis_conn).work(
        burst=True, logging_level="WARNING"
    )
    status = client.get(f"/tools/api/status/{response.json['id']}").json
    assert status["status"] == "done", status
    assert status["size"] > 0


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")
def test_tracker_samples_webm_by_timestamp(tmp_path):
    pytest.importorskip("cv2")
    from studio.media import track_faces

    source = tmp_path / "source.webm"
    run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=23:d=8",
         "-c:v", "libvpx-vp9", "-threads", "1", str(source)])
    points = track_faces(source, 1.25, 4)
    assert [timestamp for timestamp, _ in points] == [0, 2]
    assert all(0 <= center <= 1 for _, center in points)
