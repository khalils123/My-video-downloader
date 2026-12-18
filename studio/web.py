import hashlib
import math
import os
import secrets
import shutil
import time
import uuid
from .timing import seconds
from contextlib import contextmanager
from flask import (
    Blueprint,
    abort,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
)
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from werkzeug.security import check_password_hash
from werkzeug.exceptions import HTTPException
from redis.exceptions import RedisError, LockError
from .config import connection, root, project_dir, setting
from . import store, jobs

bp = Blueprint(
    "studio", __name__, url_prefix="/studio", template_folder="templates", static_folder="static"
)
COOKIE = "fvstudio_session"


class InsufficientStorage(HTTPException):
    code = 507
    description = "Insufficient free disk space."


def signer():
    # Dedicated cookie prevents interference with host application's sessions.
    return URLSafeTimedSerializer(os.environ["STUDIO_SECRET_KEY"], salt="fvstudio-auth-v1")


def identity():
    try:
        data = signer().loads(request.cookies.get(COOKIE, ""), max_age=8 * 3600)
        if (
            data.get("version")
            != hashlib.sha256(os.environ["STUDIO_PASSWORD_HASH"].encode()).hexdigest()[:16]
        ):
            return None
        if not connection().exists("fvstudio:session:" + data["sid"]):
            return None
        return data
    except (BadSignature, SignatureExpired, KeyError):
        return None


def limited(bucket, limit=10, seconds=60):
    # Ignore forwarded headers unless a trusted reverse proxy is explicitly installed.
    key = "fvstudio:rate:" + bucket
    value = connection().eval(
        "local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],ARGV[1]) end; return n",
        1,
        key,
        seconds,
    )
    return value > limit


@bp.before_request
def protect():
    request.max_content_length = (
        setting("MAX_UPLOAD_MB", 2048) * 1024**2 if request.endpoint == "studio.upload" else 1024**2
    )
    if request.endpoint == "studio.static":
        return
    if request.endpoint == "studio.login":
        return
    user = identity()
    if not user:
        if request.path.startswith("/studio/api/") or request.path.startswith("/studio/media/"):
            abort(401, "Sign in to the private studio.")
        return redirect("/studio/login")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        token = request.headers.get("X-CSRF-Token", "")
        if not secrets.compare_digest(token, user["csrf"]):
            abort(403, "Refresh the dashboard and try again.")
        if limited("mutate:" + user["sid"], limit=60):
            abort(429, "Too many requests. Please wait a minute.")


@bp.after_request
def headers(response):
    response.headers["Cache-Control"] = (
        "public, max-age=3600" if request.endpoint == "studio.static" else "no-store"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; media-src 'self' blob:; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
    )
    return response


@bp.errorhandler(RedisError)
def redis_error(exc):
    current_app.logger.exception("Studio Redis unavailable")
    return jsonify(error="Processing service unavailable. Try again shortly."), 503


@bp.errorhandler(LockError)
def busy_error(exc):
    return jsonify(error="Project is busy. Try again shortly."), 409


@bp.errorhandler(400)
@bp.errorhandler(401)
@bp.errorhandler(403)
@bp.errorhandler(404)
@bp.errorhandler(409)
@bp.errorhandler(413)
@bp.errorhandler(422)
@bp.errorhandler(429)
@bp.errorhandler(InsufficientStorage)
def api_error(exc):
    return jsonify(error=exc.description), exc.code


@bp.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        if limited("login:" + (request.remote_addr or "unknown"), limit=6, seconds=300):
            abort(429, "Too many sign-in attempts. Wait five minutes.")
        try:
            signer().loads(request.form.get("csrf", ""), salt="login", max_age=900)
        except (BadSignature, SignatureExpired):
            abort(403, "Refresh the sign-in page and try again.")
        if check_password_hash(
            os.environ["STUDIO_PASSWORD_HASH"], request.form.get("password", "")
        ):
            sid = secrets.token_hex(24)
            connection().set("fvstudio:session:" + sid, "1", ex=8 * 3600)
            data = dict(
                sid=sid,
                csrf=secrets.token_hex(24),
                version=hashlib.sha256(os.environ["STUDIO_PASSWORD_HASH"].encode()).hexdigest()[
                    :16
                ],
            )
            response = redirect("/studio/")
            response.set_cookie(
                COOKIE,
                signer().dumps(data),
                max_age=8 * 3600,
                httponly=True,
                secure=current_app.config["STUDIO_COOKIE_SECURE"],
                samesite="Strict",
                path="/studio",
            )
            return response
        error = "Incorrect password."
    return render_template(
        "studio/login.html", csrf=signer().dumps(secrets.token_hex(16), salt="login"), error=error
    )


@bp.post("/api/logout")
def logout():
    connection().delete("fvstudio:session:" + identity()["sid"])
    response = jsonify(ok=True)
    response.delete_cookie(COOKIE, path="/studio")
    return response


@bp.get("/")
def dashboard():
    return render_template("studio/dashboard.html", csrf=identity()["csrf"])


@bp.get("/api/projects")
def projects():
    return jsonify(projects=store.summaries())


@contextmanager
def editable(pid):
    with connection().lock("fvstudio:project:" + pid, timeout=30, blocking_timeout=0.1):
        p = store.get(pid)
        if not p:
            abort(404)
        if p["status"] in jobs.BUSY:
            abort(409, "Wait for processing to finish, or upload an expired project again.")
        yield p


def dispatch(p, action, clips=None):
    old = p["status"]
    p["task_token"] = uuid.uuid4().hex
    p["last_action"], p["last_clips"] = action, clips
    p.update(
        status={
            "analyze": "queued",
            "inspect": "queued",
            "preview": "preview_queued",
            "export": "export_queued",
        }[action],
        error=None,
    )
    store.save(p)
    try:
        jobs.enqueue(p["id"], action, clips, p["task_token"])
    except Exception:
        p.update(
            status="error" if old == "new" else old,
            error="Could not queue processing. Please retry.",
        )
        store.save(p)
        raise


@bp.post("/api/projects")
def upload():
    if limited("upload", limit=10, seconds=3600):
        abort(429, "Hourly upload limit reached.")
    root().mkdir(parents=True, exist_ok=True, mode=0o700)
    with connection().lock("fvstudio:upload", timeout=1800, blocking_timeout=0.1):
        active = store.count_with_statuses(jobs.BUSY)
        if active >= setting("MAX_PENDING", 10):
            abort(429, "Processing queue is full. Please wait.")
        if shutil.disk_usage(root()).free < setting("MIN_FREE_MB", 4096) * 1024**2:
            raise InsufficientStorage()
        incoming = request.files.get("file")
        if not incoming:
            abort(400, "Choose a video to upload.")
        temporary = root() / ("upload-" + uuid.uuid4().hex + ".part")
        digest, size = hashlib.sha256(), 0
        try:
            with temporary.open("wb") as target:
                while chunk := incoming.stream.read(1024**2):
                    size += len(chunk)
                    if size > setting("MAX_UPLOAD_MB", 2048) * 1024**2:
                        abort(413, "Upload exceeds the configured file limit.")
                    if shutil.disk_usage(root()).free < 512 * 1024**2:
                        raise InsufficientStorage()
                    digest.update(chunk)
                    target.write(chunk)
            if not size:
                abort(400, "The selected file is empty.")
            existing = store.duplicate(digest.hexdigest())
            if existing:
                return jsonify(id=existing["id"], duplicate=True), 200
            pid = uuid.uuid4().hex
            folder = project_dir(pid)
            folder.mkdir(parents=True, mode=0o700)
            temporary.replace(folder / "source")
            project = dict(
                id=pid,
                hash=digest.hexdigest(),
                name=(incoming.filename or "Podcast")[:160],
                created=time.time(),
                status="new",
                size=size,
                clips=[],
                progress=0,
            )
            dispatch(project, "inspect" if request.form.get("mode") == "manual" else "analyze")
            return jsonify(id=pid, duplicate=False), 202
        finally:
            temporary.unlink(missing_ok=True)


@bp.get("/api/projects/<pid>")
def project(pid):
    p = store.get(pid)
    if not p:
        abort(404)
    from .analysis import sentences

    p["sentences"] = sentences(p["transcript"]) if p.get("transcript") else []
    return jsonify(p)


def payload():
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        abort(400, "Expected a JSON object.")
    return value


def number(value, name):
    try:
        result = seconds(value)
    except (TypeError, ValueError):
        abort(400, name + " must be a number.")
    if not math.isfinite(result):
        abort(400, name + " must be finite.")
    return result


def invalidate(p):
    p["bundle"] = False
    for clip in p["clips"]:
        clip.pop("preview", None)
        clip.pop("export", None)


@bp.post("/api/projects/<pid>/clips")
def edit(pid):
    data = payload()
    with editable(pid) as p:
        clip = next((c for c in p["clips"] if c["id"] == data.get("id")), None)
        if clip is None:
            if data.get("id"):
                abort(404, "Clip not found.")
            if len(p["clips"]) >= 20 or not p.get("info"):
                abort(400, "Cannot add more clips.")
            from .analysis import metadata

            clip = dict(id=uuid.uuid4().hex[:8], revision=0, **metadata("Manual clip"))
            p["clips"].append(clip)
        start, end = number(data.get("start"), "Start"), number(data.get("end"), "End")
        if (
            start < 0
            or end > p["info"]["duration"] + 0.001
            or not (1 / max(1, p["info"].get("fps", 30)))
            <= end - start
            <= setting("MAX_CLIP_SECONDS", 600)
        ):
            abort(400, "Choose a valid range within the source (maximum 10 minutes).")
        resolution = data.get("resolution", 720)
        if resolution not in (720, 1080):
            abort(400, "Resolution must be 720 or 1080.")
        crop = number(data.get("crop", 0.5), "Crop")
        if not 0 <= crop <= 1:
            abort(400, "Crop must be between 0 and 1.")
        tags = data.get("hashtags", [])
        if (
            not isinstance(tags, list)
            or len(tags) > 12
            or any(not isinstance(t, str) or len(t) > 60 for t in tags)
        ):
            abort(400, "Use up to 12 short hashtags.")
        for key in ("captions", "silence", "tracking"):
            if not isinstance(data.get(key, True), bool):
                abort(400, key + " must be true or false.")
        for key, limit in (("title", 100), ("description", 1000), ("brand", 60)):
            if not isinstance(data.get(key, ""), str) or len(data.get(key, "")) > limit:
                abort(400, key + " is too long or invalid.")
        aspect = data.get("aspect", "9:16")
        quality = data.get("quality", "compressed")
        mode = data.get("mode", "precise")
        if (
            aspect not in ("9:16", "16:9", "1:1", "4:5", "source")
            or quality not in ("compressed", "original")
            or mode not in ("precise", "lossless")
        ):
            abort(400, "Invalid aspect, quality or encoding mode.")
        if mode == "lossless" and (
            aspect != "source"
            or any(data.get(k, True) for k in ("captions", "silence", "tracking"))
            or data.get("brand")
        ):
            abort(400, "Lossless requires source aspect and all effects disabled.")
        clip.update(
            aspect=aspect,
            quality=quality,
            mode=mode,
            start=start,
            end=end,
            resolution=resolution,
            crop=crop,
            **{k: data.get(k, True) for k in ("captions", "silence", "tracking")},
            **{k: data.get(k, "") for k in ("title", "description", "brand")},
            hashtags=tags,
            revision=clip["revision"] + 1,
        )
        p["bundle"] = False
        clip.pop("preview", None)
        clip.pop("export", None)
        store.save(p)
    return jsonify(p)


@bp.post("/api/projects/<pid>/transcript")
def edit_transcript(pid):
    data = payload()
    with editable(pid) as p:
        if not p.get("transcript"):
            abort(409, "Analyze the video first.")
        index = data.get("index")
        if not isinstance(index, int) or index < 0 or index >= len(p["transcript"]["segments"]):
            abort(400, "Invalid transcript segment.")
        text = data.get("text")
        if not isinstance(text, str) or len(text) > 2000:
            abort(400, "Use at most 2,000 characters.")
        segment = p["transcript"]["segments"][index]
        p["transcript_edited"] = True
        segment.update(text=text, words=[])  # Corrected text retains segment timing.
        invalidate(p)
        store.save(p)
    return jsonify(ok=True)


@bp.post("/api/projects/<pid>/transcript/import")
def import_transcript(pid):
    from .timing import srt_segments

    data = payload()
    with editable(pid) as project:
        if not project.get("info"):
            abort(409, "Wait for media inspection before importing captions.")
        try:
            segments = srt_segments(data.get("srt"), project["info"]["duration"])
        except ValueError as error:
            abort(400, str(error))
        project["transcript"] = dict(segments=segments, engine="reviewed-srt")
        project["transcript_edited"] = True
        invalidate(project)
        store.save(project)
    return jsonify(ok=True, cues=len(segments))


@bp.post("/api/projects/<pid>/<action>")
def action(pid, action):
    if action not in ("preview", "export", "retry", "analyze"):
        abort(404)
    data = payload()
    with editable(pid) as p:
        if p["status"] == "expired":
            abort(409, "Upload the source again; retained media has expired.")
        if action == "retry":
            dispatch(p, p.get("last_action", "analyze"), p.get("last_clips"))
        elif action == "analyze":
            dispatch(p, "analyze")
        else:
            ids = data.get("clips")
            if (
                not isinstance(ids, list)
                or not ids
                or any(not isinstance(x, str) for x in ids)
                or not set(ids) <= {c["id"] for c in p["clips"]}
            ):
                abort(400, "Select valid clips.")
            if action == "export" and any(
                not c.get("preview") for c in p["clips"] if c["id"] in ids
            ):
                abort(409, "Render and review a preview of each selected clip before exporting.")
            dispatch(p, action, list(dict.fromkeys(ids)))
    return jsonify(status="queued"), 202


@bp.get("/media/<pid>/<name>")
def media(pid, name):
    p = store.get(pid)
    if not p or p["status"] == "expired":
        abort(404)
    allowed = {"source"}
    if p.get("bundle"):
        allowed.add("reels.zip")
    for c in p["clips"]:
        for kind in ("preview", "export"):
            if c.get(kind):
                allowed.add(c[kind]["file"])
    if name not in allowed:
        abort(404)
    path = project_dir(pid) / name
    if path.is_symlink() or not path.is_file():
        abort(404)
    return send_file(
        path,
        conditional=True,
        as_attachment=name == "reels.zip" or request.args.get("download") == "1",
        download_name="podcast-source" if name == "source" else name,
        mimetype=(
            "application/zip"
            if name.endswith(".zip")
            else (
                "video/webm"
                if name == "source" and "webm" in p.get("info", {}).get("container", "")
                else "video/mp4"
            )
        ),
    )


@bp.post("/api/projects/<pid>/delete")
def delete(pid):
    with editable(pid) as p:
        shutil.rmtree(project_dir(pid), ignore_errors=True)
        with store.db() as c:
            c.execute("DELETE FROM projects WHERE id=?", (pid,))
    return jsonify(ok=True)


@bp.post("/api/projects/<pid>/preferences")
def preferences(pid):
    data = payload()
    minimum = number(data.get("min_seconds", 15), "Minimum duration")
    maximum = number(data.get("max_seconds", 90), "Maximum duration")
    count = data.get("count", 6)
    topic = data.get("topic", "")
    if (
        not 5 <= minimum <= maximum <= 180
        or not isinstance(count, int)
        or not 1 <= count <= 20
        or not isinstance(topic, str)
        or len(topic) > 200
    ):
        abort(400, "Use 5–180 seconds, 1–20 clips and a topic of at most 200 characters.")
    with editable(pid) as p:
        p["preferences"] = dict(min_seconds=minimum, max_seconds=maximum, count=count, topic=topic)
        store.save(p)
    return jsonify(ok=True)


@bp.get("/api/health")
def health():
    from rq import Worker
    from .resources import profile

    with store.db() as c:
        c.execute("SELECT 1")
    workers = Worker.all(connection=connection(), queue=jobs.queue())
    return jsonify(
        redis=bool(connection().ping()),
        workers=len(workers),
        queued=jobs.queue().count,
        resources=profile(),
        free_bytes=shutil.disk_usage(root()).free,
    )


@bp.get("/api/projects/<pid>/status")
def status(pid):
    p = store.get(pid)
    if not p:
        abort(404)
    return jsonify({k: p.get(k) for k in ("id", "status", "progress", "updated", "error")})
