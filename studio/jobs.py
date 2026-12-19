"""RQ tasks, bounded admission, repeatable exports and scheduled retention."""

import hashlib
import json
import logging
import shutil
import threading
import time
import zipfile
from contextlib import contextmanager
from rq import Queue, Retry
from .config import connection, project_dir, root, setting
from . import store
from .resources import profile
from .cancellation import check, lease_cancelled

BUSY = {"queued", "analyzing", "export_queued", "exporting", "preview_queued", "previewing"}


def queue():
    return Queue("fastvideos-studio", connection=connection())


def enqueue(pid, action="analyze", clips=None, token=None):
    job = queue().enqueue(
        process,
        pid,
        action,
        clips,
        token,
        job_timeout=10800,
        result_ttl=3600,
        failure_ttl=86400,
        retry=Retry(max=240, interval=30),
        on_failure=failed,
    )
    return job.id


def failed(job, conn, exc_type, exc_value, traceback):
    if not job.retries_left:
        p = store.get(job.args[0])
        if (
            p
            and p["status"] in BUSY
            and (len(job.args) < 4 or not job.args[3] or job.args[3] == p.get("task_token"))
        ):
            p.update(
                status="error",
                error="Processing retries exhausted. Check worker capacity and retry.",
            )
            store.save(p)


@contextmanager
def capacity(budget):
    conn = connection()
    acquired = None
    # Leave memory available for Flask, Redis, and existing download workers.
    if budget["available_gb"] >= 0.75:
        for i in range(budget["slots"]):
            lock = conn.lock(f"fvstudio:slot:{i}", timeout=120, thread_local=False)
            if lock.acquire(blocking=False):
                acquired = lock
                break
    if acquired is None:
        raise RuntimeError("Waiting for processing capacity")  # RQ delayed retry.
    stop = threading.Event()
    cancelled = threading.Event()

    def renew():
        while not stop.wait(30):
            try:
                acquired.extend(120, replace_ttl=True)
            except Exception:
                cancelled.set()
                logging.exception("Studio capacity lease lost")
                return

    thread = threading.Thread(target=renew, daemon=True)
    thread.start()
    token = lease_cancelled.set(cancelled)
    try:
        yield
        check()
    finally:
        lease_cancelled.reset(token)
        stop.set()
        thread.join(timeout=2)
        try:
            acquired.release()
        except Exception:
            logging.exception("Studio capacity release failed")


def cache_key(project, clip, preview):
    clip = {
        k: v
        for k, v in clip.items()
        if k
        not in (
            "preview",
            "export",
            "revision",
            "title",
            "description",
            "hashtags",
            "score",
            "metadata_method",
        )
    }
    # A 720p precise/compressed preview is the final encode; reuse it on export.
    same_render = (
        clip.get("resolution") == 720
        and clip.get("quality", "compressed") == "compressed"
        and clip.get("mode", "precise") == "precise"
        and clip.get("aspect", "9:16") != "source"
    )
    if same_render:
        preview = False
    payload = dict(
        renderer=2,
        source=project["hash"],
        transcript=project.get("transcript"),
        clip=clip,
        preview=preview,
    )
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:32]


def process(pid, action="analyze", selected=None, token=None):
    budget = profile()
    # Capacity exceptions are retried by RQ without marking a valid project failed.
    with capacity(budget):
        with connection().lock("fvstudio:project:" + pid, timeout=10900, blocking_timeout=1):
            project = store.get(pid)
            if (
                not project
                or project["status"] == "expired"
                or (token and project.get("task_token") != token)
            ):
                return
            folder = project_dir(pid)
            source = folder / "source"
            started = time.monotonic()
            try:
                from .media import probe, render
                from .analysis import transcribe, highlights

                if shutil.disk_usage(root()).free < setting("MIN_FREE_MB", 4096) * 1024**2:
                    raise ValueError("Insufficient free disk space for processing.")
                if action in ("analyze", "inspect"):
                    project.update(status="analyzing", progress=5, error=None)
                    store.save(project)
                    info = probe(source)
                    if info["duration"] > setting("MAX_DURATION", 14400):
                        raise ValueError("Video exceeds the configured duration limit.")
                    project.update(info=info, progress=10)
                    store.save(project)
                    if action == "inspect":
                        project.update(status="ready", progress=100)
                        store.save(project)
                        return
                    # A human transcript is authoritative across analysis retries and model changes.
                    transcript = project.get("transcript") if project.get("transcript_edited") else None
                    if not transcript:
                        if not info.get("audio", True):
                            raise ValueError("No audio track. Manual clipping is available.")
                        transcript_path = folder / "transcript.json"
                        if transcript_path.exists():
                            transcript = json.loads(transcript_path.read_text())
                        if not transcript or (
                            transcript.get("model") != budget["model"]
                            or transcript.get("settings_version") != 1
                        ):
                            transcript = transcribe(source, budget)
                            transcript_path.write_text(json.dumps(transcript), encoding="utf8")
                    if not transcript["segments"]:
                        raise ValueError("No speech detected. Try a video with clearer audio.")
                    from .metadata import generate

                    clips = generate(
                        highlights(transcript, info["duration"], **project.get("preferences", {})),
                        transcript,
                        budget["threads"],
                    )
                    existing = project.get("clips", [])
                    if existing:
                        # Explicit analysis may add suggestions, never erase manual edits.
                        for c in clips:
                            c["id"] = __import__("uuid").uuid4().hex[:8]
                        clips = (existing + clips)[:20]
                    project.update(transcript=transcript, clips=clips)
                    if not project["clips"]:
                        raise ValueError("No 15–90 second spoken highlight found in this video.")
                    project.update(
                        status="ready",
                        progress=100,
                        analysis_seconds=round(time.monotonic() - started, 2),
                        resources=budget,
                    )
                else:
                    preview = action == "preview"
                    project.update(
                        status="previewing" if preview else "exporting", progress=0, error=None
                    )
                    store.save(project)
                    clips = [c for c in project["clips"] if c["id"] in (selected or [])]
                    if not clips:
                        raise ValueError("Select at least one clip.")
                    outputs = []
                    for index, clip in enumerate(clips):
                        if shutil.disk_usage(root()).free < 512 * 1024**2:
                            raise ValueError(
                                "Storage is full. Remove old projects before retrying."
                            )
                        key = cache_key(project, clip, preview)
                        target = folder / (key + ".mp4")
                        details_file = folder / (key + ".json")
                        if not target.exists() or not details_file.exists():
                            part = folder / (key + ".part.mp4")
                            details = render(
                                source,
                                project.get("transcript") or {"segments": []},
                                clip,
                                part,
                                budget,
                                preview,
                            )
                            check()
                            part.replace(target)
                            details_file.write_text(json.dumps(details), encoding="utf8")
                        details = json.loads(details_file.read_text())
                        output = dict(file=target.name, **details, revision=clip["revision"])
                        clip["preview" if preview else "export"] = output
                        outputs.append((target, clip))
                        project["progress"] = round(100 * (index + 1) / len(clips))
                        store.save(project)
                    if not preview:
                        required = (
                            sum(target.stat().st_size for target, _ in outputs) + 512 * 1024**2
                        )
                        if shutil.disk_usage(root()).free < required:
                            raise ValueError(
                                "Not enough disk space for the ZIP. Individual exports remain available."
                            )
                        bundle = folder / "reels.zip.part"
                        with zipfile.ZipFile(
                            bundle, "w", compression=zipfile.ZIP_STORED
                        ) as archive:
                            for target, clip in outputs:
                                archive.write(target, "reel-" + clip["id"] + ".mp4")
                            archive.writestr(
                                "metadata.json",
                                json.dumps(
                                    [
                                        dict(
                                            id=c["id"],
                                            title=c["title"],
                                            description=c["description"],
                                            hashtags=c["hashtags"],
                                        )
                                        for _, c in outputs
                                    ],
                                    ensure_ascii=False,
                                    indent=2,
                                ),
                            )
                        bundle.replace(folder / "reels.zip")
                        project["bundle"] = True
                    project.update(
                        status="ready" if preview else "done",
                        render_seconds=round(time.monotonic() - started, 2),
                    )
                check()
                store.save(project)
            except Exception as exc:
                logging.exception("Studio task failed: %s %s", pid, action)
                project.update(
                    status="error",
                    error=(
                        str(exc)
                        if isinstance(exc, ValueError)
                        else "Processing failed. Check the worker log."
                    ),
                    progress=0,
                )
                store.save(project)


def cleanup():
    """Run periodically via systemd, not in request handlers or every WSGI worker."""
    now = time.time()
    conn = connection()
    with conn.lock("fvstudio:cleanup", timeout=300, blocking_timeout=1):
        # Iterate all rows; UI pagination/limits must not affect retention.
        with store.db() as c:
            rows = c.execute("SELECT data FROM projects").fetchall()
        for row in rows:
            p = json.loads(row["data"])
            lock = conn.lock("fvstudio:project:" + p["id"], timeout=60)
            if not lock.acquire(blocking=False):
                continue
            try:
                p = store.get(p["id"])
                if not p:
                    continue
                age = now - p["updated"]
                if p["status"] in BUSY:
                    if age > setting("STALE_HOURS", 6) * 3600:
                        p["task_token"] = None
                        p.update(
                            status="error",
                            error="Worker interrupted or unavailable; retry the project.",
                        )
                        store.save(p)
                    continue
                if age > setting("HISTORY_DAYS", 30) * 86400:
                    shutil.rmtree(project_dir(p["id"]), ignore_errors=True)
                    with store.db() as c:
                        c.execute("DELETE FROM projects WHERE id=?", (p["id"],))
                elif age > setting("RETENTION_HOURS", 48) * 3600 and p["status"] != "expired":
                    shutil.rmtree(project_dir(p["id"]), ignore_errors=True)
                    p.update(status="expired", transcript=None, bundle=False)
                    for clip in p.get("clips", []):
                        clip.pop("preview", None)
                        clip.pop("export", None)
                    store.save(p)
            finally:
                lock.release()
        # Partial uploads never have a DB row and get a separate stale-file sweep.
        for path in root().glob("upload-*.part"):
            if now - path.stat().st_mtime > 86400:
                path.unlink(missing_ok=True)
        for path in (root() / "projects").glob("*"):
            if path.is_dir() and not store.get(path.name) and now - path.stat().st_mtime > 86400:
                shutil.rmtree(path, ignore_errors=True)


if __name__ == "__main__":
    cleanup()
