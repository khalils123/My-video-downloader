#!/usr/bin/env python3
"""
Private Video Capture v2 — yt-dlp downloader for your OWN or licensed content.

Adds on top of v1:
  • Metadata      — yt-dlp --write-info-json + --embed-metadata, indexed in SQLite so you
                    can search your own library later.
  • Aspect ratio  — optional ffmpeg pass to 9:16 / 1:1 / 16:9, center-crop or blurred-pad.
  • Batch audio   — paste many links, pick "Audio only (mp3)".
  • Photo posts   — TikTok/Instagram "photo mode" slideshows: each image (and
                    any background audio) gets its own download link.
  • Library search — /api/library?q=... over saved metadata, sortable by views/likes;
                    /api/library/export for a manifest CSV, /api/library/hashtags for
                    a "trending in your own library" hashtag ranking.
  • Watermark removal — opt-in, corner-preset ffmpeg delogo pass. For YOUR OWN content
                    only (e.g. cross-posting your own video to another platform without
                    double branding) — not for stripping other creators' marks.
  • Bulk ZIP export — /api/export bundles several completed downloads into one zip
                    + manifest.csv (title/uploader/hashtags/date/views/likes).
  • Duplicate detection — every download is sha256-hashed against library.db; jobs
                    surface a note when the same content was downloaded before.
  • Caption burn-in — opt-in, auto-transcribes via the (optional) openai-whisper CLI
                    and burns the captions into the final video. Not installed by
                    default (needs torch — a heavy dependency); install manually with
                    `pip install openai-whisper` in the venv if you want this feature.
  • Trimming      — optional start/end timecodes (mm:ss); yt-dlp pulls just that
                    section via --download-sections where the source site supports it.
  • Playlist/channel import — opt-in checkbox; expands a playlist/channel URL into
                    up to MAX_PLAYLIST_ITEMS individual video jobs via yt-dlp
                    --flat-playlist. Falls back to the original URL untouched
                    when it isn't a playlist or expansion fails.

Jobs are queued via Redis/RQ (see worker.py) instead of in-process threads,
so job state survives a web-process restart/redeploy and concurrency is
controlled by how many `worker.py` processes you run (not MAX_CONCURRENT,
which no longer exists — run more worker instances for more concurrency).

Nothing lingers on disk: a job's files are deleted the moment every file it
produced (main file + all photos + all captions) has been downloaded at
least once. FILE_TTL_MIN is just the safety net for files that are never
downloaded at all.

Env vars (see README): DOWNLOAD_DIR,
FILE_TTL_MIN (default 30), MAX_URLS_PER_REQUEST (default 10),
DOWNLOAD_TIMEOUT_SEC (default 1800), CONVERT_TIMEOUT_SEC (default 600),
RATE_LIMIT_MAX / RATE_LIMIT_WINDOW_SEC (default 5 per 60s per IP),
MIN_FREE_DISK_MB (default 1024), ALLOWED_DOMAINS (comma-separated
hostnames; empty = allow all), MAX_FILE_SIZE_MB (default 4096),
YTDLP_MAX_RETRIES / YTDLP_RETRY_BACKOFF_SEC (default 2 retries, 5s backoff),
REDIS_HOST / REDIS_PORT / REDIS_DB (default localhost:6379/0),
RQ_QUEUE_NAME (default video-downloader), RQ_JOB_TIMEOUT_SEC,
PREVIEW_TIMEOUT_SEC (default 20), MAX_EXPORT_JOBS (default 20),
GALLERYDL_TIMEOUT_SEC (default 300), WHISPER_MODEL (default "base"),
BURN_CAPTIONS_TIMEOUT_SEC (default 900), MAX_PLAYLIST_ITEMS (default 25),
PLAYLIST_TIMEOUT_SEC (default 30), YTDLP_COOKIES_FILE (optional path to a
Netscape-format cookies.txt for working around YouTube's anti-bot check),
SITE_USER / SITE_PASSWORD (optional shared HTTP Basic Auth credentials for
sharing the site with a small trusted group — leave both unset for a fully
open site; /healthz always stays exempt so uptime checks keep working),
YTDLP_POT_PROVIDER_URL (optional base URL of a running
bgutil-ytdlp-pot-provider server — see README — for a cookie-free,
account-independent fix for YouTube's "Sign in to confirm you're not a
bot" anti-bot check), YTDLP_PROXY_URL (optional full proxy URL, e.g.
"http://user:pass@host:port", to route yt-dlp traffic through a
residential IP instead of this server's own), YTDLP_PROXY_URLS (optional
comma/newline-separated pool of proxy URLs — each retry attempt shifts
to the next one automatically, takes priority over YTDLP_PROXY_URL),
YTDLP_PLAYER_CLIENT (default "tv" — the YouTube client yt-dlp requests;
avoids the SABR streaming lockout on default web-based clients; set to
"" to use yt-dlp's own default client selection), YTDLP_JS_RUNTIME
(default "node" — JS runtime for yt-dlp-ejs to solve YouTube's "n"
challenge, needs Node.js 22.6+ installed separately; set to "" to
disable).
Needs on the server: python3, ffmpeg, yt-dlp, redis-server, and (optional)
gallery-dl (photo/gallery posts yt-dlp can't parse) and openai-whisper
(caption burn-in — not installed by default, pulls in torch).
"""
import signal
import sys
import secrets
import os, re, json, time, uuid, shutil, sqlite3, threading, subprocess, hashlib, zipfile, csv, io, hmac
from flask import (Flask, request, jsonify,
                   send_file, render_template_string, abort, Response, g)
from security import public_url, contained, csv_cell
from fvd_seo_pages import seo_pages
from media_tools import bp as media_tools_bp, cleanup_old as cleanup_media_tools
from studio import init_app as init_studio
from studio.media import run as run_media_command
from urllib.parse import urlsplit
import redis as redis_lib
from rq import Queue

DOWNLOAD_DIR        = os.environ.get("DOWNLOAD_DIR", "/var/lib/vidcapture")
FILE_TTL_MIN        = int(os.environ.get("FILE_TTL_MIN", "30"))
def _find_binary(name):
    """shutil.which() alone can miss binaries installed only in the venv if
    the caller's PATH doesn't include venv/bin (e.g. a systemd unit that
    invokes python3 by absolute path without setting Environment=PATH=...).
    Fall back to checking venv/bin directly, relative to this file."""
    local = os.path.join(os.path.dirname(sys.executable), name)
    if os.path.isfile(local) and os.access(local, os.X_OK):
        return local
    found = shutil.which(name)
    if found:
        return found
    venv_candidate = os.path.join(os.path.dirname(os.path.abspath(__file__)), "venv", "bin", name)
    return venv_candidate if os.path.exists(venv_candidate) else None

YTDLP               = _find_binary("yt-dlp") or "yt-dlp"
FFMPEG              = _find_binary("ffmpeg") or "ffmpeg"
FFPROBE             = _find_binary("ffprobe") or "ffprobe"
GALLERYDL           = _find_binary("gallery-dl")  # optional: fallback for photo/gallery posts yt-dlp can't parse
GALLERYDL_TIMEOUT_SEC = int(os.environ.get("GALLERYDL_TIMEOUT_SEC", "300"))
WHISPER             = _find_binary("whisper")  # optional: openai-whisper CLI, for auto-caption burn-in
WHISPER_MODEL       = os.environ.get("WHISPER_MODEL", "base")
BURN_CAPTIONS_TIMEOUT_SEC = int(os.environ.get("BURN_CAPTIONS_TIMEOUT_SEC", "900"))
STRIP_METADATA_TIMEOUT_SEC = int(os.environ.get("STRIP_METADATA_TIMEOUT_SEC", "120"))
WATERMARK_TIMEOUT_SEC = int(os.environ.get("WATERMARK_TIMEOUT_SEC", "300"))
MAX_URLS_PER_REQUEST = int(os.environ.get("MAX_URLS_PER_REQUEST", "10"))
DOWNLOAD_TIMEOUT_SEC = int(os.environ.get("DOWNLOAD_TIMEOUT_SEC", "1800"))
CONVERT_TIMEOUT_SEC  = int(os.environ.get("CONVERT_TIMEOUT_SEC", "600"))
RATE_LIMIT_MAX       = int(os.environ.get("RATE_LIMIT_MAX", "5"))
RATE_LIMIT_WINDOW_SEC = int(os.environ.get("RATE_LIMIT_WINDOW_SEC", "60"))
MIN_FREE_DISK_MB    = int(os.environ.get("MIN_FREE_DISK_MB", "1024"))
ALLOWED_DOMAINS     = [d.strip().lower() for d in os.environ.get("ALLOWED_DOMAINS", "").split(",") if d.strip()]
MAX_FILE_SIZE_MB    = int(os.environ.get("MAX_FILE_SIZE_MB", "4096"))
# Netscape-format cookies.txt exported from a real logged-in browser session
# (e.g. via the "Get cookies.txt LOCALLY" extension). Works around YouTube's
# "Sign in to confirm you're not a bot" anti-bot check, which datacenter/VPS
# IPs hit far more often than home IPs. Optional — leave unset to download
# without cookies as before.
YTDLP_COOKIES_FILE  = os.environ.get("YTDLP_COOKIES_FILE", "").strip()
# Base URL of a running bgutil-ytdlp-pot-provider server (see
# https://github.com/Brainicism/bgutil-ytdlp-pot-provider), e.g.
# "http://127.0.0.1:4416". Generates the PO token YouTube's bot-check
# requires without needing any account's cookies — the more durable fix,
# since it isn't tied to (and doesn't put at risk) any single login.
# Optional; leave unset to skip.
YTDLP_POT_PROVIDER_URL = os.environ.get("YTDLP_POT_PROVIDER_URL", "").strip()
# Full proxy URL yt-dlp should route through, e.g.
# "http://user:pass@host:port". Routes downloads through a
# residential/static-residential IP instead of this server's own
# (often datacenter-flagged) address. Optional; leave unset to download
# directly as before.
YTDLP_PROXY_URL     = os.environ.get("YTDLP_PROXY_URL", "").strip()
# Comma/newline-separated pool of full proxy URLs, e.g.
# "http://user:pass@ip1:port,http://user:pass@ip2:port,...". When set, each
# retry attempt automatically moves to the next proxy in the list, so one
# dead/blocked proxy doesn't fail the whole download — it just shifts to
# the next one. Takes priority over the single YTDLP_PROXY_URL.
YTDLP_PROXY_URLS    = [p.strip() for p in re.split(r"[,\n]", os.environ.get("YTDLP_PROXY_URLS", "")) if p.strip()]
# YouTube now forces SABR streaming (no direct format URLs at all) on the
# default web-based clients; the "tv" client still exposes real download
# URLs, but requires solving an "n" challenge that needs a JS runtime
# (yt-dlp-ejs + Node 22.6+) to de-throttle formats. See
# https://github.com/yt-dlp/yt-dlp/issues/12482. Both are safe no-ops for
# non-YouTube sites and when Node isn't installed. Set either to "" to
# disable.
YTDLP_PLAYER_CLIENT = os.environ.get("YTDLP_PLAYER_CLIENT", "tv").strip()
YTDLP_JS_RUNTIME    = os.environ.get("YTDLP_JS_RUNTIME", "node").strip()
# Shared-credential gate for sharing the site with a small trusted group
# (not a per-user login — everyone uses the same username/password). Leave
# both unset to keep the site fully open, as it is by default.
SITE_USER           = os.environ.get("SITE_USER", "").strip()
SITE_PASSWORD       = os.environ.get("SITE_PASSWORD", "").strip()
YTDLP_MAX_RETRIES   = int(os.environ.get("YTDLP_MAX_RETRIES", "2"))
YTDLP_RETRY_BACKOFF_SEC = int(os.environ.get("YTDLP_RETRY_BACKOFF_SEC", "5"))
PREVIEW_TIMEOUT_SEC = int(os.environ.get("PREVIEW_TIMEOUT_SEC", "20"))
MAX_EXPORT_JOBS     = int(os.environ.get("MAX_EXPORT_JOBS", "20"))
MAX_PLAYLIST_ITEMS  = int(os.environ.get("MAX_PLAYLIST_ITEMS", "25"))
PLAYLIST_TIMEOUT_SEC = int(os.environ.get("PLAYLIST_TIMEOUT_SEC", "30"))
REDIS_HOST          = os.environ.get("REDIS_HOST", "localhost")
REDIS_PORT          = int(os.environ.get("REDIS_PORT", "6379"))
REDIS_DB            = int(os.environ.get("REDIS_DB", "0"))
RQ_QUEUE_NAME       = os.environ.get("RQ_QUEUE_NAME", "video-downloader")
RQ_JOB_TIMEOUT_SEC  = int(os.environ.get("RQ_JOB_TIMEOUT_SEC",
                          str(DOWNLOAD_TIMEOUT_SEC + CONVERT_TIMEOUT_SEC + WATERMARK_TIMEOUT_SEC + 900)))
# Reserve capacity for the web server and other worker processes. A deployment
# with more workers can lower this further without changing any existing tool.
FFMPEG_THREADS = max(1, int(os.environ.get("FFMPEG_THREADS", "2")))
YTDLP_FRAGMENTS = max(1, min(8, int(os.environ.get("YTDLP_FRAGMENTS", "2"))))

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1 * 1024 * 1024  # 1MB: plenty for a list of URLs
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

@app.before_request
def require_site_auth():
    """Optional shared-credential gate (SITE_USER/SITE_PASSWORD) for sharing
    the site with a small trusted group instead of the open internet.
    No-op — site stays fully open — unless both are set."""
    origin = request.headers.get('Origin')
    if request.method not in ('GET','HEAD','OPTIONS') and origin:
        expected = os.getenv('PUBLIC_ORIGIN', '').rstrip('/')
        try:
            parsed = urlsplit(origin)
        except ValueError:
            return jsonify(error='Invalid Origin header'), 403
        same_origin = origin.rstrip('/') == expected if expected else (
            parsed.scheme in ('http','https') and parsed.netloc.lower() == request.host.lower()
            and parsed.path in ('','/') and not parsed.query and not parsed.fragment)
        if not same_origin:
            return jsonify(error='Cross-origin mutations are not allowed'), 403
    if bool(SITE_USER) != bool(SITE_PASSWORD):
        return jsonify(error="Site authentication is incompletely configured"), 503
    if not (SITE_USER and SITE_PASSWORD):
        return None
    if request.path == "/healthz":
        return None
    auth = request.authorization
    ok = bool(auth) and hmac.compare_digest((auth.username or "").encode(), SITE_USER.encode()) \
                     and hmac.compare_digest((auth.password or "").encode(), SITE_PASSWORD.encode())
    if not ok:
        return Response("Authentication required.", 401,
                        {"WWW-Authenticate": 'Basic realm="Private Video Capture"'})
    return None
@app.before_request
def isolate_downloads():
    if request.blueprint in {'studio', 'fvd_seo_pages', 'media_tools'} or request.path == '/healthz':
        return
    g.download_cookie = request.cookies.get('fv_download_owner', '')
    if not re.fullmatch(r'[a-f0-9]{64}', g.download_cookie):
        g.download_cookie = secrets.token_hex(32)
    g.download_owner = '' if (SITE_USER and SITE_PASSWORD) else hashlib.sha256(g.download_cookie.encode()).hexdigest()
    if request.path.startswith('/api/jobs/'):
        jid = request.view_args.get('jid') if request.view_args else None
        j = get_job_dict(jid) if jid else None
        if j and j.get('owner', '') != g.download_owner:
            abort(404)

@app.after_request
def protect_download_responses(response):
    if request.blueprint == 'fvd_seo_pages' and (SITE_USER or SITE_PASSWORD):
        response.headers['Cache-Control'] = 'private, no-store'
    if hasattr(g, 'download_cookie'):
        response.set_cookie('fv_download_owner', g.download_cookie, httponly=True, samesite='Strict',
                            secure=os.getenv("DOWNLOAD_COOKIE_SECURE", "1") == "1", max_age=30*86400)
        if request.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response

DB = os.path.join(DOWNLOAD_DIR, "library.db")

redis_conn = redis_lib.Redis(host=REDIS_HOST, port=REDIS_PORT, db=REDIS_DB, decode_responses=True)
# RQ stores pickled binary job payloads internally, so it needs its own
# connection WITHOUT decode_responses (which would break on non-UTF-8 bytes).
rq_redis_conn = redis_lib.Redis(host=REDIS_HOST, port=REDIS_PORT, db=REDIS_DB, decode_responses=False)
job_queue = Queue(RQ_QUEUE_NAME, connection=rq_redis_conn)
JOB_KEY_PREFIX = "vidcapture:job:"
JOB_INDEX_KEY = "vidcapture:jobs:index"


FORMATS = {
    # Prefer a single pre-merged (progressive) stream first: YouTube's separate
    # video-only/audio-only DASH streams currently hit a redirect loop / 403
    # on many clients (see https://github.com/yt-dlp/yt-dlp/issues/12482)
    # while progressive streams still download fine. Only fall back to the
    # video+audio merge path if no progressive option exists at that height.
    # Within the merge path, prefer m4a/AAC audio over the default (often
    # Opus) pick: Opus muxed into an MP4 container plays back silent on
    # plenty of players even though the audio stream is technically present.
    "1080": "best[height<=1080]/bestvideo[height<=1080]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best",
    "720":  "best[height<=720]/bestvideo[height<=720]+bestaudio[ext=m4a]/bestvideo[height<=720]+bestaudio/best",
    "best": "best/bestvideo+bestaudio[ext=m4a]/bestvideo+bestaudio",
    "audio": "bestaudio/best",
}
CANVAS = {"9x16": (720, 1280), "1x1": (720, 720), "16x9": (1280, 720)}

# Watermark removal is for YOUR OWN content only (e.g. stripping a platform
# watermark before cross-posting your own video elsewhere). Regions are
# fractions (0-1) of frame width/height so they scale to any resolution.
WATERMARK_PRESETS = {
    "bl": {"x": 0.02, "y": 0.80, "w": 0.22, "h": 0.16},
    "br": {"x": 0.76, "y": 0.80, "w": 0.22, "h": 0.16},
    "tl": {"x": 0.02, "y": 0.04, "w": 0.22, "h": 0.16},
    "tr": {"x": 0.76, "y": 0.04, "w": 0.22, "h": 0.16},
}

# TikTok/Instagram "photo mode" posts are a slideshow of images (+ optional
# background audio) rather than a single video stream.
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".mov", ".m4v")
AUDIO_EXTS = (".mp3", ".m4a", ".aac", ".opus", ".ogg", ".wav")
SKIP_EXTS = (".part", ".info.json", ".srt", ".vtt")

def parse_timecode(s):
    """Accepts plain seconds ("90"), MM:SS, or H:MM:SS. Returns int seconds,
    or None for empty/invalid input."""
    s = (s or "").strip()
    if not s:
        return None
    parts = s.split(":")
    if len(parts) > 3 or not all(re.match(r"^\d+$", p) for p in parts):
        return None
    seconds = 0
    for p in parts:
        seconds = seconds * 60 + int(p)
    return seconds

def cookies_args():
    if YTDLP_COOKIES_FILE and os.path.isfile(YTDLP_COOKIES_FILE):
        return ["--cookies", YTDLP_COOKIES_FILE]
    return []

def pot_provider_args():
    if YTDLP_POT_PROVIDER_URL:
        return ["--extractor-args", "youtubepot-bgutilhttp:base_url=%s" % YTDLP_POT_PROVIDER_URL]
    return []

def proxy_for_attempt(attempt=0):
    from egress import proxy_url
    upstream = YTDLP_PROXY_URLS[attempt % len(YTDLP_PROXY_URLS)] if YTDLP_PROXY_URLS else YTDLP_PROXY_URL or None
    return ['--proxy', proxy_url(upstream)]

def youtube_client_args():
    args = []
    if YTDLP_PLAYER_CLIENT:
        args += ["--extractor-args", "youtube:player_client=%s" % YTDLP_PLAYER_CLIENT]
    if YTDLP_JS_RUNTIME:
        args += ["--js-runtimes", YTDLP_JS_RUNTIME]
    return args

def expand_playlist_urls(url):
    """Best-effort: if `url` points at a playlist/channel, return up to
    MAX_PLAYLIST_ITEMS individual video URLs from it. Falls back to [url]
    when it isn't a playlist, or expansion fails/times out."""
    cmd = [YTDLP, "--flat-playlist", "--skip-download", "--no-warnings",
           "--playlist-end", str(MAX_PLAYLIST_ITEMS), "--print", "%(webpage_url)s"] + \
          cookies_args() + pot_provider_args() + proxy_for_attempt() + youtube_client_args() + [url]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=PLAYLIST_TIMEOUT_SEC)
    except (subprocess.TimeoutExpired, OSError):
        return [url]
    found = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line and line not in found:
            found.append(line)
        if len(found) >= MAX_PLAYLIST_ITEMS:
            break
    return found if found else [url]

def classify_outdir(outdir):
    files = os.listdir(outdir)
    content = [f for f in files if not f.endswith(SKIP_EXTS)]
    images = sorted(f for f in content if f.lower().endswith(IMAGE_EXTS))
    videos = [f for f in content if f.lower().endswith(VIDEO_EXTS)]
    audios = [f for f in content if f.lower().endswith(AUDIO_EXTS)]
    return images, videos, audios

def try_gallerydl_fallback(url, outdir):
    """Best-effort fallback for photo/gallery posts yt-dlp's TikTok extractor
    doesn't recognize (e.g. /photo/ slideshow URLs). gallery-dl nests output
    in extractor/user subdirectories; flatten anything it produced into
    outdir directly so classify_outdir() finds it."""
    if not GALLERYDL:
        return False
    from egress import proxy_url
    cmd = [GALLERYDL, "--proxy", proxy_url(), "-o", "base-directory=%s" % outdir, url]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=GALLERYDL_TIMEOUT_SEC)
    except (subprocess.TimeoutExpired, OSError):
        return False
    if proc.returncode != 0:
        return False
    moved = False
    for root, _dirs, files in os.walk(outdir):
        if root == outdir:
            continue
        for f in files:
            src = os.path.join(root, f)
            dst = os.path.join(outdir, f)
            if os.path.exists(dst):
                base, ext = os.path.splitext(f)
                dst = os.path.join(outdir, "%s_%s%s" % (base, uuid.uuid4().hex[:6], ext))
            shutil.move(src, dst)
            moved = True
    for root, _dirs, _files in os.walk(outdir, topdown=False):
        if root != outdir and not os.listdir(root):
            os.rmdir(root)
    return moved

# ── db ──────────────────────────────────────────────────────────────────────
class ClosingConnection(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()

def db():
    c = sqlite3.connect(DB, timeout=30, factory=ClosingConnection)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS library(
            id TEXT PRIMARY KEY, url TEXT, title TEXT, uploader TEXT, upload_date TEXT,
            duration REAL, view_count INTEGER, like_count INTEGER, tags TEXT,
            filename TEXT, size INTEGER, created REAL)""")
        cols = {row["name"] for row in c.execute("PRAGMA table_info(library)")}
        if "content_hash" not in cols:
            c.execute("ALTER TABLE library ADD COLUMN content_hash TEXT")
        if "owner" not in cols:
            c.execute("ALTER TABLE library ADD COLUMN owner TEXT NOT NULL DEFAULT ''")
        c.execute("CREATE INDEX IF NOT EXISTS library_owner_created ON library(owner,created DESC)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_library_hash ON library(content_hash)")
init_db()

def file_sha256(path, chunk_size=1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()

def find_duplicate(content_hash, exclude_job_id):
    if not content_hash:
        return None
    with db() as c:
        row = c.execute("SELECT title, uploader, created FROM library WHERE content_hash=? AND id!=? AND owner=? "
                        "ORDER BY created DESC LIMIT 1", (content_hash, exclude_job_id, (get_job_dict(exclude_job_id) or {}).get("owner", ""))).fetchone()
    return dict(row) if row else None

# ── helpers ──────────────────────────────────────────────────────────────────
def client_ip():
    # Header trust applies to an explicitly trusted peer, not every caller.
    peer = request.remote_addr or "unknown"
    if os.environ.get("TRUST_PROXY_HEADERS") != "1":
        return peer
    import ipaddress
    try:
        address = ipaddress.ip_address(peer)
        networks = [ipaddress.ip_network(value.strip()) for value in
                    os.getenv("TRUSTED_PROXY_CIDRS", "127.0.0.1/32,::1/128").split(",")]
        if any(address in network for network in networks):
            return str(ipaddress.ip_address(request.headers.get("X-Real-IP", "")))
    except ValueError:
        pass  # Malformed headers/config never allow an attacker-selected rate bucket.
    return peer


def rate_limited(ip, scope="download"):
    key = "vidcapture:rate:" + hashlib.sha256(f"{scope}:{ip}".encode()).hexdigest()
    try:
        count = redis_conn.eval("local n=redis.call('INCR',KEYS[1]); "
            "if n==1 then redis.call('EXPIRE',KEYS[1],ARGV[1]) end; return n",
            1, key, RATE_LIMIT_WINDOW_SEC)
        return count > RATE_LIMIT_MAX
    except redis_lib.RedisError:
        return True  # Fail closed when the processing service is unavailable.

def has_disk_space():
    try:
        return shutil.disk_usage(DOWNLOAD_DIR).free >= MIN_FREE_DISK_MB * 1024 * 1024
    except OSError:
        return False

def domain_allowed(url):
    if not ALLOWED_DOMAINS:
        return True
    m = re.match(r"^https?://([^/:?#]+)", url)
    if not m:
        return False
    host = m.group(1).lower()
    return any(host == d or host.endswith("." + d) for d in ALLOWED_DOMAINS)

def is_safe_url(url):
    return public_url(url)

# ── job store (Redis-backed; survives web-process restarts) ─────────────────
_JOB_JSON_FIELDS = {"meta", "subs", "photos", "served_photos", "served_subs", "duplicate"}
_JOB_JSON_DICT_FIELDS = {"meta", "duplicate"}  # these default to {} empty; others default to []
_JOB_FLOAT_FIELDS = {"progress", "created", "finished"}
_JOB_INT_FIELDS = {"size", "trim_start", "trim_end"}
_JOB_BOOL_FIELDS = {"captions", "watermark", "served_file", "burn_captions", "strip_metadata", "smart_auto", "smart_moving"}

def _encode_field(key, value):
    if value is None:
        return ""
    if key in _JOB_JSON_FIELDS:
        return json.dumps(value)
    if key in _JOB_BOOL_FIELDS:
        return "1" if value else "0"
    return str(value)

def _decode_field(key, raw):
    if key == "owner":
        return raw or ""
    if raw is None or raw == "":
        if key in _JOB_JSON_FIELDS:
            return {} if key in _JOB_JSON_DICT_FIELDS else []
        return None
    if key in _JOB_JSON_FIELDS:
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return {} if key in _JOB_JSON_DICT_FIELDS else []
    if key in _JOB_FLOAT_FIELDS:
        try:
            return float(raw)
        except ValueError:
            return 0.0
    if key in _JOB_INT_FIELDS:
        try:
            return int(raw)
        except ValueError:
            return 0
    if key in _JOB_BOOL_FIELDS:
        return raw == "1"
    return raw

class RedisJob:
    """Dict-like view over a job's Redis hash, read/written field-by-field."""
    __slots__ = ("id",)

    def __init__(self, jid):
        self.id = jid

    def _key(self):
        return JOB_KEY_PREFIX + self.id

    def __getitem__(self, key):
        return _decode_field(key, redis_conn.hget(self._key(), key))

    def get(self, key, default=None):
        raw = redis_conn.hget(self._key(), key)
        if raw is None:
            return default
        return _decode_field(key, raw)

    def __setitem__(self, key, value):
        redis_conn.hset(self._key(), key, _encode_field(key, value))
        if key == "status" and value in ("done", "error"):
            redis_conn.hset(self._key(), "finished", str(time.time()))

    def exists(self):
        return redis_conn.exists(self._key()) == 1

def create_job(jid, **fields):
    key = JOB_KEY_PREFIX + jid
    mapping = {k: _encode_field(k, v) for k, v in fields.items()}
    redis_conn.hset(key, mapping=mapping)
    redis_conn.zadd(JOB_INDEX_KEY, {jid: fields.get("created") or time.time()})

def get_job_dict(jid):
    raw = redis_conn.hgetall(JOB_KEY_PREFIX + jid)
    if not raw:
        return None
    return {k: _decode_field(k, v) for k, v in raw.items()}

def list_job_ids(limit=10000):
    return redis_conn.zrevrange(JOB_INDEX_KEY, 0, limit - 1)

def delete_job_record(jid):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", jid):
        return
    redis_conn.delete(JOB_KEY_PREFIX + jid)
    redis_conn.zrem(JOB_INDEX_KEY, jid)
    shutil.rmtree(os.path.join(DOWNLOAD_DIR, jid), ignore_errors=True)

class _OnCloseWrapper:
    """send_file() responses use direct_passthrough=True, which makes Werkzeug's
    get_app_iter() hand the WSGI server response.response directly — bypassing
    the ClosingIterator that would normally call Response.close() (and thus
    Response.call_on_close callbacks). The real WSGI server only ever calls
    .close() on *this* object, so the cleanup hook has to live here instead."""
    __slots__ = ("_wrapped", "_callback", "_done")

    def __init__(self, wrapped, callback):
        self._wrapped = wrapped
        self._callback = callback
        self._done = False

    def __iter__(self):
        return iter(self._wrapped)

    def __getattr__(self, name):
        return getattr(self._wrapped, name)

    def close(self):
        try:
            close = getattr(self._wrapped, "close", None)
            if close:
                close()
        finally:
            if not self._done:
                self._done = True
                self._callback()

def on_response_close(resp, callback):
    resp.response = _OnCloseWrapper(resp.response, callback)
    return resp

def load_meta(outdir):
    for f in os.listdir(outdir):
        if f.endswith(".info.json"):
            try:
                with open(os.path.join(outdir, f), encoding="utf-8") as fh:
                    d = json.load(fh)
                desc = d.get("description") or ""
                tag_field = d.get("tags") or []
                combined, seen = [], set()
                for t in re.findall(r"#(\w+)", desc) + list(tag_field):
                    t = str(t).lstrip("#").strip()
                    if t and t.lower() not in seen:
                        seen.add(t.lower())
                        combined.append(t)
                return {
                    "title": d.get("title"),
                    "uploader": d.get("uploader") or d.get("channel"),
                    "upload_date": d.get("upload_date"),
                    "duration": d.get("duration"),
                    "view_count": d.get("view_count"),
                    "like_count": d.get("like_count"),
                    "tags": ",".join(str(t) for t in tag_field)[:500],
                    "hashtags": combined[:40],
                    "description": desc[:2000],
                }
            except Exception:
                return {}
    return {}

def convert_aspect(src, dst, ratio, mode):
    W, H = CANVAS[ratio]
    if mode == "crop":
        vf = "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d" % (W, H, W, H)
        cmd = [FFMPEG, "-y", "-i", src, "-vf", vf, "-c:a", "copy",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-threads", str(FFMPEG_THREADS), dst]
    else:  # blurred-pad background — blur a downscaled copy, then scale back up (much cheaper
           # than blurring at full resolution: ~16x fewer pixels, single-pass boxblur)
        sw, sh = max(2, W // 4), max(2, H // 4)
        fc = ("split=2[bg][fg];"
              "[bg]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
              "boxblur=6:1,scale=%d:%d[bgb];"
              "[fg]scale=%d:%d:force_original_aspect_ratio=decrease[fgs];"
              "[bgb][fgs]overlay=(W-w)/2:(H-h)/2" % (sw, sh, sw, sh, W, H, W, H))
        cmd = [FFMPEG, "-y", "-i", src, "-filter_complex", fc, "-map", "0:a?",
               "-c:a", "aac", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
               "-threads", str(FFMPEG_THREADS), dst]
    try:
        return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=CONVERT_TIMEOUT_SEC).returncode
    except subprocess.TimeoutExpired:
        return -1

def probe_dims(path):
    cmd = [FFPROBE, "-v", "error", "-select_streams", "v:0",
           "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", path]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.strip()
        w, h = out.split("x")
        return int(w), int(h)
    except Exception:
        return None

def remove_watermark(src, dst, region):
    dims = probe_dims(src)
    if not dims:
        return False
    W, H = dims
    x = max(0, int(region["x"] * W))
    y = max(0, int(region["y"] * H))
    w = max(2, int(region["w"] * W))
    h = max(2, int(region["h"] * H))
    vf = "delogo=x=%d:y=%d:w=%d:h=%d" % (x, y, w, h)
    cmd = [FFMPEG, "-y", "-i", src, "-vf", vf, "-c:v", "libx264",
           "-preset", "veryfast", "-crf", "20", "-c:a", "copy", dst]
    try:
        return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=WATERMARK_TIMEOUT_SEC).returncode == 0
    except subprocess.TimeoutExpired:
        return False

def generate_whisper_srt(video_path, outdir):
    """Auto-transcribe via the (optional) openai-whisper CLI. Returns the
    generated .srt path, or None if whisper isn't installed or fails/times out."""
    if not WHISPER:
        return None
    cmd = [WHISPER, video_path, "--model", WHISPER_MODEL, "--output_format", "srt",
           "--output_dir", outdir, "--task", "transcribe"]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=BURN_CAPTIONS_TIMEOUT_SEC)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0:
        return None
    srt_path = os.path.join(outdir, os.path.splitext(os.path.basename(video_path))[0] + ".srt")
    return srt_path if os.path.exists(srt_path) else None

def burn_subtitles(src, dst, srt_path):
    # ffmpeg's subtitles filter treats ':' and '\' specially in its own arg parsing
    escaped = srt_path.replace("\\", "\\\\").replace(":", "\\:")
    cmd = [FFMPEG, "-y", "-i", src, "-vf", "subtitles=%s" % escaped, "-c:a", "copy",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-threads", str(FFMPEG_THREADS), dst]
    try:
        return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=BURN_CAPTIONS_TIMEOUT_SEC).returncode == 0
    except subprocess.TimeoutExpired:
        return False

def strip_metadata(src, dst):
    """Stream-copy pass that drops container metadata (GPS, device model,
    source-app tags, etc.) — a privacy cleanup, not a fingerprint/content-ID
    workaround: it doesn't touch the actual audio/video data."""
    cmd = [FFMPEG, "-y", "-i", src, "-map_metadata", "-1", "-c", "copy", dst]
    try:
        return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=STRIP_METADATA_TIMEOUT_SEC).returncode == 0
    except subprocess.TimeoutExpired:
        return False

def _run_ytdlp_once(cmd, job):
    proc = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(__file__), "process_exec.py"), *cmd], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, bufsize=1, start_new_session=True)
    timer = threading.Timer(DOWNLOAD_TIMEOUT_SEC, lambda: os.killpg(proc.pid, signal.SIGKILL) if proc.poll() is None else None)
    timer.start()
    error_lines = []
    try:
        for line in proc.stdout:
            m = re.search(r"(\d{1,3}(?:\.\d)?)%", line)
            if m:
                try:
                    job["progress"] = min(99.0, float(m.group(1)))
                except ValueError:
                    pass
            if line.strip().startswith(("ERROR:", "WARNING:")):
                error_lines.append(re.sub(r"https?://\S+", "<remote>", line.strip())[:1000])
                error_lines = error_lines[-20:]
        proc.wait()
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        timed_out = not timer.is_alive()
        timer.cancel()
    return proc.returncode, timed_out, error_lines

def run_job(job_id):
    """RQ task entry point. Concurrency = number of running worker.py processes."""
    job = RedisJob(job_id)
    if not job.exists():
        return
    job["status"] = "downloading"
    outdir = os.path.join(DOWNLOAD_DIR, job_id)
    os.makedirs(outdir, exist_ok=True)
    fmt = FORMATS.get(job["format"], FORMATS["1080"])
    outtmpl = os.path.join(outdir, "%(title).120B%(playlist_index&_{0}|)s.%(ext)s")
    base_cmd = [YTDLP, "-f", fmt, "-o", outtmpl, "--no-playlist", "--newline",
           "--concurrent-fragments", str(YTDLP_FRAGMENTS),
           "--restrict-filenames", "--no-mtime", "--progress",
           "--write-info-json", "--embed-metadata",
           "--max-filesize", "%dM" % MAX_FILE_SIZE_MB] + cookies_args() + pot_provider_args() + youtube_client_args()
    if job.get("captions"):
        base_cmd += ["--write-subs", "--write-auto-subs", "--sub-langs", "all", "--convert-subs", "srt"]
    if job["format"] == "audio":
        base_cmd += ["--extract-audio", "--audio-format", "mp3"]
    else:
        base_cmd += ["--merge-output-format", "mp4"]
    trim_start, trim_end = job.get("trim_start"), job.get("trim_end")
    if trim_start is not None or trim_end is not None:
        section = "*%s-%s" % (trim_start if trim_start is not None else 0,
                              trim_end if trim_end is not None else "inf")
        base_cmd += ["--download-sections", section, "--force-keyframes-at-cuts"]
    try:
        attempts = YTDLP_MAX_RETRIES + 1
        returncode, timed_out, error_lines = 1, False, []
        for attempt in range(attempts):
            job["progress"] = 0.0
            proxy_args = proxy_for_attempt(attempt)
            cmd = base_cmd + proxy_args + ["--downloader-args", "ffmpeg:-http_proxy " + proxy_args[1]] + [job["url"]]
            returncode, timed_out, error_lines = _run_ytdlp_once(cmd, job)
            if returncode == 0 or timed_out:
                break
            if attempt < attempts - 1:
                job["status"] = "retrying"
                time.sleep(YTDLP_RETRY_BACKOFF_SEC)
                job["status"] = "downloading"
        if returncode != 0 and not timed_out:
            # yt-dlp couldn't parse this URL at all (e.g. TikTok/Instagram
            # photo-post slideshows) — gallery-dl has broader gallery support
            job["status"] = "downloading"
            if try_gallerydl_fallback(job["url"], outdir):
                returncode = 0
        if returncode != 0:
            job["status"] = "error"
            if timed_out:
                job["error"] = "Download timed out."
            else:
                detail = error_lines[-1] if error_lines else ""
                if "max-filesize" in detail.lower():
                    job["error"] = "The file exceeds the %dMB size cap." % MAX_FILE_SIZE_MB
                elif detail:
                    job["error"] = "Download failed after %d attempt(s): %s" % (
                        attempts, re.sub(r"^(ERROR|WARNING):\s*", "", detail))
                else:
                    job["error"] = ("Download failed after %d attempt(s). The site may be "
                                    "unsupported or the link is protected/expired/region-locked."
                                    % attempts)
            return

        images, videos, audios = classify_outdir(outdir)
        # A stray image alongside a real video is treated as a thumbnail and
        # ignored (see the else branch below). But with no video at all, any
        # image(s) present are the actual content — a photo post can be a
        # single photo, not just multi-image slideshows.
        is_slideshow = bool(images) and not videos

        if is_slideshow:
            # TikTok/Instagram "photo mode" post: no single "video" file to
            # save, so expose each image (and any audio track) as its own
            # download link instead of a zip, same pattern as captions below.
            job["status"] = "packaging"
            job["photos"] = images
            primary = os.path.join(outdir, audios[0]) if audios else None
        else:
            media = videos + audios
            if not media:
                media = [f for f in os.listdir(outdir) if not f.endswith(SKIP_EXTS)]
            if not media:
                job["status"] = "error"
                job["error"] = "No file was produced."
                return
            media.sort(key=lambda f: os.path.getsize(os.path.join(outdir, f)), reverse=True)
            primary = os.path.join(outdir, media[0])

            # optional watermark removal (your own content only; video only)
            wm_pos = job.get("watermark_pos")
            if job.get("watermark") and wm_pos in WATERMARK_PRESETS and job["format"] != "audio":
                job["status"] = "watermarking"
                base = os.path.splitext(media[0])[0]
                dst = os.path.join(outdir, "%s.nowm.mp4" % base)
                if remove_watermark(primary, dst, WATERMARK_PRESETS[wm_pos]) and os.path.exists(dst):
                    primary = dst

            # optional aspect-ratio conversion (video only)
            ratio = job.get("convert")
            if ratio in CANVAS and job["format"] != "audio":
                job["status"] = "converting"
                base = os.path.splitext(media[0])[0]
                dst = os.path.join(outdir, "%s.%s.mp4" % (base, ratio))
                rc = convert_aspect(primary, dst, ratio, job.get("convert_mode", "blur"))
                if rc == 0 and os.path.exists(dst):
                    primary = dst

            # optional Whisper auto-caption burn-in (last video step, so
            # captions match the final reframed dimensions; video only)
            if job.get("burn_captions") and job["format"] != "audio":
                job["status"] = "captioning"
                srt_path = generate_whisper_srt(primary, outdir)
                if srt_path:
                    base = os.path.splitext(os.path.basename(primary))[0]
                    dst = os.path.join(outdir, "%s.cc.mp4" % base)
                    if burn_subtitles(primary, dst, srt_path) and os.path.exists(dst):
                        primary = dst

            # Experimental cleanup. On detection failure, keep original video.
            if job.get("smart_auto") and job["format"] != "audio" and primary:
                job["status"] = "watermarking"
                smart_dir = os.path.join(outdir, "smart_watermark_output")
                smart_cmd = [
                    sys.executable,
                    os.path.join(os.path.dirname(__file__), "smart_watermark_remover.py"),
                    primary, "--auto", "--workers", "1", "-o", smart_dir
                ]
                if job.get("smart_moving"):
                    smart_cmd.append("--moving")
                expected = os.path.join(
                    smart_dir, os.path.splitext(os.path.basename(primary))[0] + "_clean.mp4"
                )
                try:
                    run_media_command(smart_cmd, timeout=600)
                    if os.path.isfile(expected) and os.path.getsize(expected) > 0:
                        primary = expected
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    app.logger.warning("Smart watermark processing failed for job %s", job_id)

            # optional metadata strip (privacy cleanup; video or audio, final step)
            if job.get("strip_metadata"):
                job["status"] = "cleaning"
                base, ext = os.path.splitext(primary)
                dst = base + ".clean" + ext
                if strip_metadata(primary, dst) and os.path.exists(dst):
                    primary = dst

        job["file"] = primary
        job["filename"] = os.path.basename(primary) if primary else None
        job["size"] = os.path.getsize(primary) if primary else 0
        job["subs"] = sorted(f for f in os.listdir(outdir) if f.endswith((".srt", ".vtt")))
        job["progress"] = 100.0
        job["status"] = "done"

        # duplicate detection: hash the primary file and check past downloads
        # (skipped for photo posts with no single "file" to hash)
        content_hash = None
        if primary:
            try:
                content_hash = file_sha256(primary)
                job["duplicate"] = find_duplicate(content_hash, job_id) or {}
            except OSError:
                pass

        meta = load_meta(outdir)
        job["meta"] = meta
        try:
            with db() as c:
                c.execute("""INSERT OR REPLACE INTO library
                    (id,url,title,uploader,upload_date,duration,view_count,like_count,tags,filename,size,created,content_hash,owner)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (job_id, job["url"], meta.get("title"), meta.get("uploader"),
                     meta.get("upload_date"), meta.get("duration"), meta.get("view_count"),
                     meta.get("like_count"), meta.get("tags"), job["filename"],
                     job["size"], job["created"], content_hash, job.get("owner", "")))
        except Exception:
            pass
    except Exception as e:  # noqa: BLE001
        job["status"] = "error"
        job["error"] = "Processing failed. Check the server log."

def cleanup_once():
    now = time.time()
    active = {"queued", "downloading", "converting", "retrying", "watermarking",
              "packaging", "captioning", "cleaning"}
    for jid in list_job_ids():
        j = get_job_dict(jid)
        created = (j.get("finished") or j.get("created")) if j else None
        if j and j.get("status") in active:
            continue
        if created is None or now - created > FILE_TTL_MIN * 60:
            delete_job_record(jid)
    # sweep orphaned job directories with no matching Redis record
    # (e.g. left behind by a Redis flush or an old in-memory-jobs deploy)
    try:
        for name in os.listdir(DOWNLOAD_DIR):
            path = os.path.join(DOWNLOAD_DIR, name)
            if not re.fullmatch(r"[a-f0-9]{12}", name) or not os.path.isdir(path) or redis_conn.exists(JOB_KEY_PREFIX + name):
                continue
            if now - os.path.getmtime(path) > FILE_TTL_MIN * 60:
                shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass

def cleanup_loop():
    while True:
        try:
            cleanup_once()
            cleanup_media_tools()
        except (redis_lib.RedisError, OSError):
            app.logger.exception("Cleanup paused: Redis unavailable")
        time.sleep(300)

# Only the web process runs cleanup — worker.py sets VIDCAPTURE_WORKER before
# importing this module so N worker processes don't all sweep redundantly.
if not os.environ.get("VIDCAPTURE_WORKER"):
    threading.Thread(target=cleanup_loop, daemon=True).start()

# ── routes ────────────────────────────────────────────────────────────────────
@app.get("/healthz")
def healthz():
    checks = {}
    ok = True

    try:
        redis_conn.ping()
        checks["redis"] = "ok"
    except Exception as e:
        checks["redis"] = "error"
        ok = False

    try:
        with db() as c:
            c.execute("SELECT 1").fetchone()
        checks["database"] = "ok"
    except Exception as e:
        checks["database"] = "error"
        ok = False

    try:
        checks["disk"] = "ok" if has_disk_space() else "low"
        if checks["disk"] != "ok":
            ok = False
    except Exception as e:
        checks["disk"] = "error"
        ok = False

    return jsonify({"status": "ok" if ok else "degraded", "checks": checks}), (200 if ok else 503)

@app.route("/")
def index():
    return render_template_string(APP_HTML, studio_enabled=os.getenv("STUDIO_ENABLED") == "1")

@app.post("/api/preview")
def preview():
    if rate_limited(client_ip()):
        return jsonify({"error": "Too many requests. Please slow down and try again shortly."}), 429
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify(error="Expected a JSON object"), 400
    if not isinstance(data.get("url", ""), str):
        return jsonify(error="Invalid URL"), 400
    url = (data.get("url") or "").strip()
    if not re.match(r"^https?://", url):
        return jsonify({"error": "Invalid URL"}), 400
    if not is_safe_url(url) or not domain_allowed(url):
        return jsonify({"error": "This URL isn't allowed"}), 400
    cache_key = "vidcapture:preview:" + hashlib.sha256(url.encode()).hexdigest()
    cached = redis_conn.get(cache_key)
    if cached:
        try:
            return jsonify(json.loads(cached))
        except ValueError:
            redis_conn.delete(cache_key)
    cmd = [YTDLP, "-j", "--no-playlist", "--skip-download", "--no-warnings"] + \
          cookies_args() + pot_provider_args() + proxy_for_attempt() + youtube_client_args() + [url]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=PREVIEW_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        return jsonify({"error": "Preview timed out"}), 504
    except OSError:
        return jsonify({"error": "Preview unavailable"}), 500
    if proc.returncode != 0:
        return jsonify({"error": "Couldn't fetch a preview for this link"}), 422
    try:
        lines = [l for l in proc.stdout.strip().splitlines() if l.strip()]
        info = json.loads(lines[-1]) if lines else {}
    except (ValueError, IndexError):
        return jsonify({"error": "Couldn't parse preview data"}), 422
    preview_data = {
        "title": info.get("title"),
        "thumbnail": info.get("thumbnail"),
        "duration": info.get("duration"),
        "uploader": info.get("uploader") or info.get("channel"),
        "view_count": info.get("view_count"),
    }
    redis_conn.set(cache_key, json.dumps(preview_data), ex=120)
    return jsonify(preview_data)

@app.post("/api/jobs")
def submit():
    if rate_limited(client_ip()):
        return jsonify({"error": "Too many requests. Please slow down and try again shortly."}), 429
    if not has_disk_space():
        return jsonify({"error": "Server storage is full. Try again later."}), 507
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify(error="Expected a JSON object"), 400
    if not isinstance(data.get("urls", []), list) or any(not isinstance(u, str) for u in data.get("urls", [])):
        return jsonify(error="urls must be a list of strings"), 400
    urls = (data.get("urls") or [])[:MAX_URLS_PER_REQUEST]
    expand_playlist = bool(data.get("expand_playlist"))
    fmt = data.get("format", "1080")
    if fmt not in FORMATS:
        fmt = "1080"
    convert = data.get("convert", "none")
    convert = convert if convert in CANVAS else "none"
    convert_mode = "crop" if data.get("convert_mode") == "crop" else "blur"
    captions = bool(data.get("captions"))
    watermark = bool(data.get("watermark"))
    watermark_pos = data.get("watermark_pos", "bl")
    watermark_pos = watermark_pos if watermark_pos in WATERMARK_PRESETS else "bl"
    burn_captions = bool(data.get("burn_captions"))
    strip_meta = bool(data.get("strip_metadata"))
    smart_auto = bool(data.get("smart_auto"))
    smart_moving = smart_auto and bool(data.get("smart_moving"))
    trim_start = parse_timecode(data.get("trim_start"))
    trim_end = parse_timecode(data.get("trim_end"))
    if trim_start is not None and trim_end is not None and trim_start >= trim_end:
        return jsonify({"error": "Trim start must be before trim end."}), 400
    if job_queue.count >= int(os.getenv("MAX_PENDING_DOWNLOADS", "100")):
        return jsonify(error="Download queue is full. Please retry later."), 429
    resolved_urls = []
    for u in urls:
        u = (u or "").strip()
        if not re.match(r"^https?://", u):
            continue
        if not is_safe_url(u) or not domain_allowed(u):
            continue
        if expand_playlist:
            resolved_urls.extend(expand_playlist_urls(u))
        else:
            resolved_urls.append(u)
    if expand_playlist:
        resolved_urls = resolved_urls[:MAX_PLAYLIST_ITEMS]

    created = []
    for u in resolved_urls:
        if not is_safe_url(u) or not domain_allowed(u):
            continue
        jid = uuid.uuid4().hex[:12]
        create_job(jid, id=jid, owner=g.download_owner, url=u, format=fmt, convert=convert,
                   convert_mode=convert_mode, captions=captions,
                   watermark=watermark, watermark_pos=watermark_pos,
                   burn_captions=burn_captions, strip_metadata=strip_meta,
                   smart_auto=smart_auto, smart_moving=smart_moving,
                   trim_start=trim_start, trim_end=trim_end,
                   status="queued", progress=0.0, file=None,
                   filename=None, error=None, meta={}, subs=[], photos=[],
                   served_file=False, served_photos=[], served_subs=[], duplicate={},
                   created=time.time())
        job_queue.enqueue(run_job, jid, job_timeout=RQ_JOB_TIMEOUT_SEC)
        created.append(jid)
    return jsonify({"created": created})

@app.get("/api/jobs")
def list_jobs():
    keys = ("id", "url", "status", "progress", "filename", "error", "size", "meta", "subs", "photos", "duplicate")
    out = []
    for jid in list_job_ids():
        j = get_job_dict(jid)
        if j and j.get("owner", "") == g.download_owner:
            out.append({k: j.get(k) for k in keys})
    return jsonify({"jobs": out})

@app.post("/api/jobs/<jid>/delete")
def delete_job(jid):
    j = get_job_dict(jid)
    if j and j.get("status") not in ("done", "error"):
        return jsonify(error="Wait for this job to finish before deleting it."), 409
    if j:
        delete_job_record(jid)
    return jsonify({"ok": True})

@app.get("/api/jobs/<jid>/file")
def download(jid):
    j = get_job_dict(jid)
    if not j or j.get("status") != "done" or not j.get("file"):
        abort(404)
    path = os.path.realpath(j["file"])
    if not contained(path, os.path.join(DOWNLOAD_DIR, jid)) or not os.path.exists(path):
        abort(404)
    return send_file(path, as_attachment=True, download_name=j["filename"])

@app.get("/api/jobs/<jid>/sub/<int:idx>")
def sub(jid, idx):
    j = get_job_dict(jid)
    if not j:
        abort(404)
    subs = j.get("subs") or []
    if idx < 0 or idx >= len(subs):
        abort(404)
    path = os.path.realpath(os.path.join(DOWNLOAD_DIR, jid, subs[idx]))
    if not contained(path, os.path.join(DOWNLOAD_DIR, jid)) or not os.path.exists(path):
        abort(404)
    return send_file(path, as_attachment=True, download_name=subs[idx])

@app.get("/api/jobs/<jid>/photo/<int:idx>")
def photo(jid, idx):
    j = get_job_dict(jid)
    if not j:
        abort(404)
    photos = j.get("photos") or []
    if idx < 0 or idx >= len(photos):
        abort(404)
    path = os.path.realpath(os.path.join(DOWNLOAD_DIR, jid, photos[idx]))
    if not contained(path, os.path.join(DOWNLOAD_DIR, jid)) or not os.path.exists(path):
        abort(404)
    return send_file(path, as_attachment=True, download_name=photos[idx])

@app.post("/api/export")
def export():
    if rate_limited(client_ip()):
        return jsonify({"error": "Too many requests. Please slow down and try again shortly."}), 429
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify(error="Expected a JSON object"), 400
    if not isinstance(data.get("job_ids", []), list) or any(not isinstance(i, str) for i in data.get("job_ids", [])):
        return jsonify(error="job_ids must be a list of strings"), 400
    job_ids = list(dict.fromkeys(data.get("job_ids") or []))[:MAX_EXPORT_JOBS]
    jobs = [j for j in (get_job_dict(jid) for jid in job_ids) if j and j.get("status") == "done" and j.get("owner", "") == getattr(g, "download_owner", "")]
    if not jobs:
        return jsonify({"error": "None of the selected downloads are ready to export."}), 400

    export_dir = os.path.join(DOWNLOAD_DIR, "_exports")
    os.makedirs(export_dir, exist_ok=True)
    zip_path = os.path.join(export_dir, "%s.zip" % uuid.uuid4().hex[:12])

    fieldnames = ["filename", "title", "uploader", "hashtags", "upload_date", "view_count", "like_count", "url"]
    rows = []
    used_names = set()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as zf:
        for j in jobs:
            meta = j.get("meta") or {}
            srcs = ([j["file"]] if j.get("file") else []) + \
                   [os.path.join(DOWNLOAD_DIR, j["id"], p) for p in (j.get("photos") or [])]
            for src in srcs:
                if not contained(src, os.path.join(DOWNLOAD_DIR, j['id'])) or not os.path.isfile(src):
                    continue
                arcname = os.path.basename(src)
                base, ext = os.path.splitext(arcname)
                candidate, n = arcname, 1
                while candidate in used_names:
                    candidate = "%s_%d%s" % (base, n, ext)
                    n += 1
                used_names.add(candidate)
                zf.write(src, arcname=candidate)
                rows.append({
                    "filename": candidate, "title": meta.get("title") or "",
                    "uploader": meta.get("uploader") or "", "hashtags": " ".join(meta.get("hashtags") or []),
                    "upload_date": meta.get("upload_date") or "", "view_count": meta.get("view_count") or "",
                    "like_count": meta.get("like_count") or "", "url": j.get("url") or "",
                })
        csv_buf = io.StringIO()
        writer = csv.DictWriter(csv_buf, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows({k: csv_cell(v) for k, v in row.items()} for row in rows)
        zf.writestr("manifest.csv", csv_buf.getvalue())

    if not rows:
        os.remove(zip_path)
        return jsonify({"error": "None of the selected downloads have files to export."}), 400

    resp = send_file(zip_path, as_attachment=True, download_name="export.zip")
    def _cleanup():
        try:
            os.remove(zip_path)
        except OSError:
            pass
        for j in jobs:
            delete_job_record(j["id"])
    return on_response_close(resp, _cleanup)

LIBRARY_SORT_COLUMNS = {"created": "created", "views": "view_count", "likes": "like_count"}

@app.get("/api/library")
def library():
    q = (request.args.get("q") or "").strip()
    sort_col = LIBRARY_SORT_COLUMNS.get(request.args.get("sort"), "created")
    with db() as c:
        if q:
            like = "%" + q + "%"
            rows = c.execute(f"""SELECT * FROM library
                WHERE owner=? AND (title LIKE ? OR uploader LIKE ? OR tags LIKE ?)
                ORDER BY {sort_col} DESC LIMIT 100""", (g.download_owner, like, like, like)).fetchall()
        else:
            rows = c.execute(f"SELECT * FROM library WHERE owner=? ORDER BY {sort_col} DESC LIMIT 100", (g.download_owner,)).fetchall()
    return jsonify({"items": [dict(r) for r in rows]})

@app.get("/api/library/export")
def library_export():
    sort_col = LIBRARY_SORT_COLUMNS.get(request.args.get("sort"), "views")
    with db() as c:
        rows = c.execute(f"SELECT * FROM library WHERE owner=? ORDER BY {sort_col} DESC", (g.download_owner,)).fetchall()
    fieldnames = ["title", "uploader", "upload_date", "view_count", "like_count", "tags", "filename", "url", "created"]
    csv_buf = io.StringIO()
    writer = csv.DictWriter(csv_buf, fieldnames=fieldnames)
    writer.writeheader()
    for r in rows:
        writer.writerow({k: csv_cell(r[k]) for k in fieldnames})
    data = io.BytesIO(csv_buf.getvalue().encode())
    return send_file(data, as_attachment=True, download_name="library_export.csv", mimetype="text/csv")

@app.get("/api/library/hashtags")
def library_hashtags():
    limit = min(max(request.args.get("limit", 20, type=int) or 20, 1), 100)
    with db() as c:
        rows = c.execute("SELECT tags, view_count FROM library WHERE owner=? AND tags IS NOT NULL AND tags != ''", (g.download_owner,)).fetchall()
    counts, weighted = {}, {}
    for r in rows:
        for tag in (t.strip() for t in (r["tags"] or "").split(",")):
            if not tag:
                continue
            key = tag.lower()
            counts[key] = counts.get(key, 0) + 1
            weighted[key] = weighted.get(key, 0) + (r["view_count"] or 0)
    ranked = sorted(counts, key=lambda k: (weighted.get(k, 0), counts[k]), reverse=True)[:limit]
    return jsonify({"hashtags": [{"tag": k, "count": counts[k], "views": weighted.get(k, 0)} for k in ranked]})

# ── templates ──────────────────────────────────────────────────────────────────
BASE_CSS = """
:root{
 --bg:#0E1524; --fg:#E6EBF5; --accent:#F6A73B; --accent-shadow:rgba(246,167,59,.16);
 --muted:#7C8AA8; --card:#161F33; --border:#2A3853; --border-hover:#3a4a6b;
 --btn-fg:#241605; --done:#35D6A0; --done-fg:#04231a; --error:#F2627E;
 --banner-bg:rgba(246,167,59,.10); --banner-border:rgba(246,167,59,.3); --banner-fg:#F6C77B;
 --link:#7FA8FF; --glow:rgba(91,157,255,.10);
}
:root[data-theme="light"]{
 --bg:#F5F7FB; --fg:#1B2333; --accent:#B9720A; --accent-shadow:rgba(185,114,10,.16);
 --muted:#5B6B8C; --card:#FFFFFF; --border:#DCE3F0; --border-hover:#B9C4D9;
 --btn-fg:#241605; --done:#1E9E73; --done-fg:#eafff5; --error:#C23A54;
 --banner-bg:rgba(185,114,10,.08); --banner-border:rgba(185,114,10,.25); --banner-fg:#7A4A06;
 --link:#2A5FD9; --glow:rgba(91,157,255,.06);
}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;background:var(--bg);color:var(--fg);
 font-family:system-ui,-apple-system,"Segoe UI",Roboto,"Noto Nastaliq Urdu",sans-serif;
 background-image:radial-gradient(1000px 500px at 80% -10%,var(--glow),transparent 60%);
 transition:background-color .2s,color .2s}
.wrap{max-width:880px;margin:0 auto;padding:26px 18px 60px}
.eyebrow{font-size:11px;letter-spacing:.3em;color:var(--accent);font-weight:600}
h1{font-size:26px;font-weight:800;letter-spacing:-.02em;margin:6px 0 2px}
.sub{color:var(--muted);font-size:13px;margin-bottom:20px}
.card{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:16px;margin-bottom:14px}
textarea,input,select{background:var(--bg);color:var(--fg);border:1px solid var(--border);
 border-radius:10px;padding:11px 12px;font-size:14px;font-family:inherit}
textarea{width:100%;min-height:92px;resize:vertical;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px}
textarea:focus,input:focus,select:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-shadow)}
.controls{display:flex;gap:8px;flex-wrap:wrap;margin-top:11px;align-items:center}
.controls label{font-size:11px;color:var(--muted);margin-right:2px}
.btn{background:var(--accent);color:var(--btn-fg);border:none;font-weight:700;font-size:14px;
 padding:11px 18px;border-radius:10px;cursor:pointer;margin-left:auto}
.btn.ghost{background:transparent;color:var(--fg);border:1px solid var(--border);font-weight:600;margin-left:0}
.btn:disabled{opacity:.5;cursor:not-allowed}
.note{font-size:12px;color:var(--muted);line-height:1.5;margin-top:10px}
.job{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:12px 13px;margin-bottom:9px}
.job .u{font-size:12px;color:var(--muted);font-family:ui-monospace,monospace;word-break:break-all}
.job .t{font-size:13.5px;font-weight:600;margin-bottom:3px;word-break:break-all}
.meta{font-size:11px;color:var(--muted);margin-top:3px}
.bar{height:6px;background:var(--bg);border:1px solid var(--border);border-radius:3px;overflow:hidden;margin:8px 0}
.bar>i{display:block;height:100%;background:var(--accent);width:0;transition:width .3s}
.bar.done>i{background:var(--done);width:100%}
.bar.error>i{background:var(--error);width:100%}
.st{font-size:11px;text-transform:uppercase;letter-spacing:.1em;color:var(--muted)}
.st.done{color:var(--done)}.st.error{color:var(--error)}.st.downloading,.st.converting,.st.retrying,.st.watermarking,.st.packaging,.st.captioning,.st.cleaning{color:var(--accent)}
.err{color:var(--error);font-size:12px;margin-top:4px}
a.dl{display:inline-block;margin-top:8px;background:var(--done);color:var(--done-fg);font-weight:700;
 font-size:13px;padding:8px 14px;border-radius:9px;text-decoration:none}
.top{display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;gap:10px}
.toggles{display:flex;gap:8px;flex-wrap:wrap} :focus-visible{outline:2px solid var(--accent);outline-offset:3px} @media(max-width:600px){.top{flex-wrap:wrap}}
.toggles .btn.ghost{padding:8px 12px;font-size:12px}
.banner{background:var(--banner-bg);border:1px solid var(--banner-border);color:var(--banner-fg);
 font-size:12px;padding:9px 12px;border-radius:10px;margin-bottom:16px;line-height:1.5}
.libitem{border-bottom:1px solid var(--border);padding:8px 0;font-size:13px}
.libitem .m{font-size:11px;color:var(--muted)}
.tags{margin-top:7px;font-size:12px;color:var(--link);line-height:1.6;word-break:break-word}
.subrow{margin-top:7px;font-size:12px;color:var(--muted)}
.subdl{display:inline-block;margin:3px 6px 0 0;background:var(--bg);border:1px solid var(--border);
 color:var(--fg);font-size:12px;padding:5px 10px;border-radius:8px;text-decoration:none;cursor:pointer}
.subdl:hover{border-color:var(--border-hover)}
.preview{display:flex;gap:10px;align-items:center;background:var(--bg);border:1px solid var(--border);
 border-radius:10px;padding:8px 10px;margin-top:8px}
.preview img{width:52px;height:52px;object-fit:cover;border-radius:6px;flex-shrink:0;background:var(--border)}
.preview .pinfo{flex:1;min-width:0}
.preview .ptitle{font-size:12.5px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.preview .pmeta{font-size:11px;color:var(--muted)}
.preview .premove{cursor:pointer;color:var(--muted);font-size:16px;padding:0 4px;flex-shrink:0}
.preview .premove:hover{color:var(--error)}
"""


# FVD_UI_SEO_2026_V1
BASE_CSS += '\n/* FVD_UI_SEO_2026_V1: responsive, accessible site refinements */\n.wrap{max-width:1000px;padding:clamp(16px,3vw,30px) clamp(14px,3vw,26px) 64px}\n.top{flex-wrap:wrap;align-items:center}\n.top h1{font-size:clamp(25px,4vw,36px)}\n.card{box-shadow:0 8px 28px rgba(0,0,0,.06)}\n.btn,.fvd-cta{min-height:44px}\n:focus-visible{outline:3px solid var(--accent);outline-offset:3px}\n.fvd-hero{padding:clamp(20px,4vw,34px);margin:16px 0;border-radius:18px;border:1px solid var(--border);\n background:linear-gradient(120deg,var(--card),var(--bg));}\n.fvd-hero h2{font-size:clamp(23px,4vw,38px);line-height:1.18;margin:0 0 12px;letter-spacing:-.035em}\n.fvd-hero p{color:var(--muted);font-size:15px;line-height:1.7;max-width:68ch}\n.fvd-eyebrow{font-size:11px;font-weight:750;color:var(--accent);letter-spacing:.16em;text-transform:uppercase;margin:0 0 12px}\n.fvd-actions{display:flex;gap:10px;flex-wrap:wrap;margin-top:18px}\n.fvd-cta{display:inline-flex;align-items:center;justify-content:center;padding:12px 18px;border-radius:10px;text-decoration:none;\n background:var(--accent);color:var(--btn-fg);font-weight:750}\n.fvd-cta.secondary{background:var(--card);color:var(--fg);border:1px solid var(--border)}\n.fvd-section{margin:26px 0}\n.fvd-section h2{font-size:22px;margin:0 0 12px}\n.fvd-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}\n.fvd-feature{display:block;padding:18px;border:1px solid var(--border);background:var(--card);border-radius:14px;\n text-decoration:none;color:var(--fg)}\n.fvd-feature:hover{border-color:var(--accent);transform:translateY(-1px)}\n.fvd-feature strong{display:block;font-size:15px;margin-bottom:7px}\n.fvd-feature span{display:block;color:var(--muted);font-size:13px;line-height:1.55}\n.fvd-how{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}\n.fvd-step{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:16px;font-size:13px;line-height:1.6}\n.fvd-step b{display:block;font-size:14px;margin-bottom:4px}\n.fvd-footer{margin-top:32px;padding-top:16px;border-top:1px solid var(--border);font-size:12px;color:var(--muted);line-height:1.8}\n.fvd-footer a{color:var(--link);margin-right:16px}\n@media(max-width:700px){.fvd-grid,.fvd-how{grid-template-columns:1fr}.controls{align-items:stretch}\n .controls select,.controls input:not([type=checkbox]){max-width:100%}.fvd-cta{flex:1}.toggles{margin-left:auto}}\n'


# FVD_CONTENT_MOBILE_2026_V2
BASE_CSS += '/* FVD_CONTENT_MOBILE_2026_V2: mobile polish & light rendering */\nhtml{scroll-behavior:smooth}\nbody{overflow-wrap:anywhere}\n.fvd-section{content-visibility:auto;contain-intrinsic-size:auto 380px}\n.fvd-faq details{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:14px 16px;margin:8px 0}\n.fvd-faq summary{font-weight:700;cursor:pointer;min-height:28px}\n.fvd-faq p{margin:9px 0 2px;color:var(--muted);line-height:1.7}\n.fvd-guides p{color:var(--muted);line-height:1.75;max-width:76ch}\n.fvd-guide-nav{display:flex;gap:10px;flex-wrap:wrap;margin-top:10px}\n.fvd-guide-nav a{color:var(--link);padding:8px 0}\n@media(max-width:700px){.wrap{padding-left:14px;padding-right:14px}\n .top{gap:12px}.controls{gap:9px}.controls .btn{width:100%;margin:5px 0}\n .controls select{min-height:44px;flex:1 1 135px}.controls input:not([type=checkbox]){min-height:44px}\n .fvd-hero{padding:20px 16px}.fvd-feature{padding:16px}.fvd-actions a{width:100%}\n .fvd-footer a{display:inline-block;padding:7px 2px}}\n@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}*,*::before,*::after{transition:none!important;animation:none!important}}\n'

APP_HTML = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Fast Videos Downloader | Video Downloader &amp; Free Media Tools</title>
<meta name="description" content="Download media you own or have permission to use. Edit, compress, convert video, clean audio, create GIFs and generate thumbnails with Fast Videos Downloader.">
<link rel="canonical" href="https://fastvideosdownloader.com/">
<meta name="robots" content="index,follow,max-image-preview:large">
<meta property="og:type" content="website">
<meta property="og:title" content="Fast Videos Downloader — Video &amp; Media Tools">
<meta property="og:description" content="Download permitted media and use online video editing, compression, conversion and GIF tools.">
<meta property="og:url" content="https://fastvideosdownloader.com/">
<meta name="twitter:card" content="summary">
<script type="application/ld+json">{"@context":"https://schema.org","@type":"WebSite","name":"Fast Videos Downloader","url":"https://fastvideosdownloader.com/"}</script>
<style>""" + BASE_CSS + """</style></head>
<body><div class="wrap">
 <div class="top">
  <div><div class="eyebrow" data-i18n="eyebrow">PRIVATE CAPTURE</div><h1 data-i18n="title">Video Capture</h1></div>
  <div class="toggles">
   {% if studio_enabled %}<a class="btn ghost" href="/studio/">Podcast Studio ↗</a>{% endif %}
   <button class="btn ghost" id="theme-toggle" title="Toggle theme">🌙</button>
   <button class="btn ghost" id="lang-toggle">اردو</button>
  </div>
 </div>
 <div class="banner" data-i18n="banner">For content you own or are licensed to download — your own uploads, client or product footage, and public-domain / Creative-Commons material. Watermark removal is for your own content only (e.g. cross-posting your own video to another platform).</div>
 <!-- media-tools-homepage-entry-v1 -->
 <div class="card" style="display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;border-color:var(--accent)">
  <div style="flex:1;min-width:205px">
   <div style="font-size:17px;font-weight:800;margin-bottom:4px">Media Tools Studio</div>
   <div class="note" style="margin:0">Edit, compress, convert, enhance, generate subtitles, clean audio, and make GIFs or thumbnails.</div>
  </div>
  <a href="/tools/" class="btn" style="display:inline-block;text-decoration:none;margin-left:0;white-space:nowrap">Open Media Tools</a>
 </div>
 <section class="fvd-hero" aria-label="Welcome to Fast Videos Downloader">
  <div class="fvd-eyebrow">Video downloader &amp; creator tools</div>
  <h2>Download, edit and convert videos in one place</h2>
  <p>Save videos you own or are allowed to download. Upload your own media to compress videos, convert formats, edit clips, clean audio and make GIFs — with simple tools that work on mobile.</p>
  <div class="fvd-actions"><a class="fvd-cta" href="#download-form">Download a video</a><a class="fvd-cta secondary" href="/tools/">Open Media Tools</a></div>
 </section>
 <div id="download-form" class="card">
  <textarea id="urls" data-i18n-ph="urls_ph" placeholder="Paste one or more links, one per line…"></textarea>
  <div id="previews"></div>
  <div class="controls">
   <label data-i18n="quality">Quality</label>
   <select id="fmt">
    <option value="1080" data-i18n="fmt_1080">Up to 1080p</option>
    <option value="720" data-i18n="fmt_720">Up to 720p</option>
    <option value="best" data-i18n="fmt_best">Best</option>
    <option value="audio" data-i18n="fmt_audio">Audio (mp3)</option>
   </select>
   <label data-i18n="reframe">Reframe</label>
   <select id="conv">
    <option value="none" data-i18n="conv_none">Keep original</option>
    <option value="9x16" data-i18n="conv_9x16">9:16 (Reels/TikTok)</option>
    <option value="1x1" data-i18n="conv_1x1">1:1 (Square)</option>
    <option value="16x9" data-i18n="conv_16x9">16:9 (YouTube)</option>
   </select>
   <select id="cmode">
    <option value="blur" data-i18n="cmode_blur">Blurred pad</option>
    <option value="crop" data-i18n="cmode_crop">Center crop</option>
   </select>
   <label style="display:flex;align-items:center;gap:6px;margin-left:2px"><input type="checkbox" id="caps" style="width:auto;accent-color:#F6A73B"> <span data-i18n="captions_label">Captions</span></label>
   <label style="display:flex;align-items:center;gap:6px;margin-left:2px"><input type="checkbox" id="wm" style="width:auto;accent-color:#F6A73B"> <span data-i18n="watermark_label">Remove watermark (own content only)</span></label>
   <select id="wmpos">
    <option value="bl" data-i18n="wmpos_bl">Bottom-left</option>
    <option value="br" data-i18n="wmpos_br">Bottom-right</option>
    <option value="tl" data-i18n="wmpos_tl">Top-left</option>
    <option value="tr" data-i18n="wmpos_tr">Top-right</option>
   </select>
   <label style="display:flex;align-items:center;gap:6px;margin-left:2px"><input type="checkbox" id="burncc" style="width:auto;accent-color:#F6A73B"> <span data-i18n="burn_captions_label">Auto-burn captions (Whisper)</span></label>
   <label style="display:flex;align-items:center;gap:6px;margin-left:2px"><input type="checkbox" id="stripmeta" style="width:auto;accent-color:#F6A73B"> <span data-i18n="strip_metadata_label">Strip metadata (privacy)</span></label>
   <label style="display:flex;align-items:center;gap:6px;margin-left:2px"><input type="checkbox" id="smartauto" style="width:auto;accent-color:#F6A73B"> Auto-detect watermark (experimental)</label>
   <label style="display:flex;align-items:center;gap:6px;margin-left:2px"><input type="checkbox" id="smartmoving" style="width:auto;accent-color:#F6A73B"> Track moving watermark (experimental; requires auto-detect)</label>
   <label style="display:flex;align-items:center;gap:6px;margin-left:2px"><input type="checkbox" id="expandpl" style="width:auto;accent-color:#F6A73B"> <span data-i18n="expand_playlist_label">Import playlist/channel (all videos)</span></label>
   <label data-i18n="trim_label">Trim</label>
   <input id="trimstart" data-i18n-ph="trim_start_ph" placeholder="Start (mm:ss)" style="width:110px">
   <input id="trimend" data-i18n-ph="trim_end_ph" placeholder="End (mm:ss)" style="width:110px">
   <button class="btn" id="go" data-i18n="btn_download">Download</button>
  </div>
  <p class="note" data-i18n="note_text">Server downloads, embeds metadata, and (optionally) reframes each file. A Save button appears when it's ready.</p>
  <p class="err" id="submitErr"></p>
 </div>

 <div id="exportBar" class="controls" style="display:none"></div>
 <div id="jobs"></div>

 <div class="card">
  <div class="controls" style="margin-top:0">
   <input id="q" data-i18n-ph="lib_ph" placeholder="Search your library (title, uploader, tag)" style="flex:1">
   <select id="libsort">
    <option value="created" data-i18n="sort_newest">Newest</option>
    <option value="views" data-i18n="sort_views">Most viewed</option>
    <option value="likes" data-i18n="sort_likes">Most liked</option>
   </select>
   <button class="btn ghost" id="search" data-i18n="btn_search">Search</button>
   <button class="btn ghost" id="exportLib" data-i18n="export_csv">Export CSV</button>
  </div>
  <div id="lib" class="note"></div>
  <div id="hashtagSuggest" class="note"></div>
 </div>
 <section class="fvd-section" aria-label="Free media tools">
  <h2>Explore media tools</h2>
  <div class="fvd-grid">
   <a class="fvd-feature" href="/video-compressor/"><strong>Video compressor</strong><span>Reduce video file sizes with adjustable quality settings.</span></a>
   <a class="fvd-feature" href="/video-converter/"><strong>Video converter</strong><span>Convert your own clips and audio files to useful formats.</span></a>
   <a class="fvd-feature" href="/video-editor/"><strong>Video editor</strong><span>Trim, rotate and adjust your videos using a web-based workspace.</span></a>
   <a class="fvd-feature" href="/tools/"><strong>More media tools</strong><span>Create GIFs and thumbnails, clean audio and explore optional subtitle features.</span></a>
  </div>
 </section>
 <section class="fvd-section" aria-label="How to use the downloader">
  <h2>How it works</h2>
  <div class="fvd-how">
   <div class="fvd-step"><b>1. Paste a link</b>Use a video URL for content you own or have permission to save.</div>
   <div class="fvd-step"><b>2. Choose settings</b>Select resolution and any optional processing features.</div>
   <div class="fvd-step"><b>3. Save your file</b>Download it after processing finishes. Site compatibility varies.</div>
  </div>
 </section>
 <section class="fvd-section fvd-guides" aria-label="About the video tools">
  <h2>Video downloads, editing and file conversion</h2>
  <p>Fast Videos Downloader brings common media tasks together in a browser. For videos you own or are authorized to process, paste a supported link in the downloader, choose your settings, and save the result when the job completes. Available source platforms and formats can change, so some links will not work.</p>
  <p>Already have a video on your device? Open Media Tools to upload it for compression, conversion, trimming or audio processing. Compressing usually reduces file size at the expense of some quality, while converting changes the format to suit another device or application.</p>
  <div class="fvd-guide-nav"><a href="/video-compressor/">Compression guide</a><a href="/video-converter/">Conversion guide</a><a href="/video-editor/">Editing guide</a></div>
 </section>
 <section class="fvd-section fvd-faq" aria-label="Frequently asked questions">
  <h2>Frequently asked questions</h2>
  <details><summary>Can I use the downloader on an iPhone?</summary><p>Yes, the website is designed for mobile browsers. File downloads and supported output formats depend on your device and browser.</p></details>
  <details><summary>What videos can I download or edit?</summary><p>Use videos you created, own, or have permission to download and edit. Respect each source platform's terms and the rights of other creators.</p></details>
  <details><summary>Does compression reduce video quality?</summary><p>Often, yes. Smaller files normally involve a tradeoff between size and image detail. Try a higher-quality setting if the result is too blurry.</p></details>
  <details><summary>Are uploaded videos kept permanently?</summary><p>Media Tools uploads are intended to be temporary and are subject to the server's configured cleanup schedule. Do not upload sensitive files unless you are comfortable with server-side processing.</p></details>
 </section>
 <footer class="fvd-footer"><a href="/">Home</a><a href="/tools/">Media Tools</a><a href="/video-compressor/">Compressor</a><a href="/video-converter/">Converter</a><a href="/video-editor/">Editor</a>
 <p>Use only content you own or are authorized to process. Some external video services restrict downloading.</p></footer>
</div>
<script>
const $=s=>document.querySelector(s);
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function fmtSize(b){if(!b)return'';const u=['B','KB','MB','GB'];let i=0,n=b;while(n>=1024&&i<3){n/=1024;i++}return n.toFixed(1)+' '+u[i];}

// ── theme ────────────────────────────────────────────────────────────────
function applyTheme(theme){
  document.documentElement.setAttribute('data-theme',theme);
  localStorage.setItem('theme',theme);
  $('#theme-toggle').textContent=theme==='dark'?'☀️':'🌙';
}
let THEME=localStorage.getItem('theme')||(matchMedia('(prefers-color-scheme: light)').matches?'light':'dark');
applyTheme(THEME);
$('#theme-toggle').addEventListener('click',()=>{THEME=THEME==='dark'?'light':'dark';applyTheme(THEME);});

// ── language ─────────────────────────────────────────────────────────────
const STRINGS={
 en:{eyebrow:'PRIVATE CAPTURE',title:'Video Capture',
  banner:'For content you own or are licensed to download — your own uploads, client or product footage, and public-domain / Creative-Commons material. Watermark removal is for your own content only (e.g. cross-posting your own video to another platform).',
  urls_ph:'Paste one or more links, one per line…',quality:'Quality',fmt_1080:'Up to 1080p',fmt_720:'Up to 720p',fmt_best:'Best',fmt_audio:'Audio (mp3)',
  reframe:'Reframe',conv_none:'Keep original',conv_9x16:'9:16 (Reels/TikTok)',conv_1x1:'1:1 (Square)',conv_16x9:'16:9 (YouTube)',
  cmode_blur:'Blurred pad',cmode_crop:'Center crop',captions_label:'Captions',watermark_label:'Remove watermark (own content only)',
  wmpos_bl:'Bottom-left',wmpos_br:'Bottom-right',wmpos_tl:'Top-left',wmpos_tr:'Top-right',
  btn_download:'Download',note_text:"Server downloads, embeds metadata, and (optionally) reframes each file. A Save button appears when it's ready.",
  lib_ph:'Search your library (title, uploader, tag)',btn_search:'Search',lib_empty:'No saved items yet.',
  save_file:'Save file',photo:'Photo',captions_prefix:'Captions:',photos_prefix:'Photos:',views:'views',
  copy_desc:'Copy description',copied:'Copied ✓',remove:'Remove',fetching:'Fetching…',done_label:'Done',
  preview_loading:'Loading preview…',preview_failed:'No preview available',lang_name:'اردو',
  select_export:'Select',selected:'selected',clear_selection:'Clear',export_zip:'Export as ZIP',
  duplicate_note:"You've downloaded this before as",
  sort_newest:'Newest',sort_views:'Most viewed',sort_likes:'Most liked',export_csv:'Export CSV',
  hashtags_heading:'Trending in your library:',burn_captions_label:'Auto-burn captions (Whisper)',
  strip_metadata_label:'Strip metadata (privacy)',
  trim_label:'Trim',trim_start_ph:'Start (mm:ss)',trim_end_ph:'End (mm:ss)',trim_error:'Trim start must be before trim end.',
  expand_playlist_label:'Import playlist/channel (all videos)'},
 ur:{eyebrow:'ذاتی کیپچر',title:'ویڈیو کیپچر',
  banner:'صرف اپنے یا لائسنس یافتہ مواد کے لیے — آپ کی اپنی اپلوڈز، کلائنٹ یا پروڈکٹ فوٹیج، اور پبلک ڈومین / کریئیٹو کامنز مواد۔ واٹر مارک ہٹانا صرف آپ کے اپنے مواد کے لیے ہے۔',
  urls_ph:'ایک یا زیادہ لنکس پیسٹ کریں، ہر لائن میں ایک…',quality:'کوالٹی',fmt_1080:'1080p تک',fmt_720:'720p تک',fmt_best:'بہترین',fmt_audio:'صرف آڈیو (mp3)',
  reframe:'ری فریم',conv_none:'اصل رکھیں',conv_9x16:'9:16 (ریلز/ٹک ٹاک)',conv_1x1:'1:1 (مربع)',conv_16x9:'16:9 (یوٹیوب)',
  cmode_blur:'دھندلا پیڈ',cmode_crop:'مرکزی کراپ',captions_label:'کیپشنز',watermark_label:'واٹر مارک ہٹائیں (صرف اپنا مواد)',
  wmpos_bl:'نیچے بائیں',wmpos_br:'نیچے دائیں',wmpos_tl:'اوپر بائیں',wmpos_tr:'اوپر دائیں',
  btn_download:'ڈاؤن لوڈ',note_text:'سرور ڈاؤن لوڈ کرتا ہے، میٹا ڈیٹا شامل کرتا ہے، اور (اختیاری طور پر) ہر فائل کو ری فریم کرتا ہے۔ تیار ہونے پر سیو بٹن ظاہر ہوگا۔',
  lib_ph:'اپنی لائبریری تلاش کریں (عنوان، اپ لوڈر، ٹیگ)',btn_search:'تلاش کریں',lib_empty:'ابھی تک کوئی محفوظ آئٹم نہیں۔',
  save_file:'فائل محفوظ کریں',photo:'تصویر',captions_prefix:'کیپشنز:',photos_prefix:'تصاویر:',views:'ملاحظات',
  copy_desc:'تفصیل کاپی کریں',copied:'کاپی ہو گیا ✓',remove:'ہٹائیں',fetching:'حاصل ہو رہا ہے…',done_label:'مکمل',
  preview_loading:'پیش منظر لوڈ ہو رہا ہے…',preview_failed:'پیش منظر دستیاب نہیں',lang_name:'English',
  select_export:'منتخب کریں',selected:'منتخب',clear_selection:'صاف کریں',export_zip:'ZIP کے طور پر برآمد کریں',
  duplicate_note:'آپ یہ پہلے ڈاؤن لوڈ کر چکے ہیں بطور',
  sort_newest:'تازہ ترین',sort_views:'زیادہ دیکھی گئی',sort_likes:'زیادہ پسند کی گئی',export_csv:'CSV برآمد کریں',
  hashtags_heading:'آپ کی لائبریری میں رجحان ساز:',burn_captions_label:'خودکار کیپشنز جلائیں (Whisper)',
  strip_metadata_label:'میٹا ڈیٹا ہٹائیں (پرائیویسی)',
  trim_label:'ٹرم',trim_start_ph:'شروع (mm:ss)',trim_end_ph:'اختتام (mm:ss)',trim_error:'ٹرم کا آغاز اختتام سے پہلے ہونا چاہیے۔',
  expand_playlist_label:'پلے لسٹ/چینل درآمد کریں (تمام ویڈیوز)'}
};
let LANG=localStorage.getItem('lang')||'en';
function t(key){return (STRINGS[LANG]&&STRINGS[LANG][key])||STRINGS.en[key]||key;}
function applyLanguage(){
  document.documentElement.setAttribute('lang',LANG==='ur'?'ur':'en');
  document.documentElement.setAttribute('dir',LANG==='ur'?'rtl':'ltr');
  document.querySelectorAll('[data-i18n]').forEach(el=>{el.textContent=t(el.getAttribute('data-i18n'));});
  document.querySelectorAll('[data-i18n-ph]').forEach(el=>{el.placeholder=t(el.getAttribute('data-i18n-ph'));});
  $('#lang-toggle').textContent=t('lang_name');
  render(lastJobs);
  renderPreviews();
  renderExportBar();
  loadHashtagSuggestions();
}
$('#lang-toggle').addEventListener('click',()=>{LANG=LANG==='en'?'ur':'en';localStorage.setItem('lang',LANG);applyLanguage();});

// ── preview / paste-and-go ───────────────────────────────────────────────
let previewCache={};
let previewTimer=null;
function detectUrls(text){return [...new Set(text.split(/\\s+/).map(s=>s.trim()).filter(u=>/^https?:\\/\\//.test(u)))];}
function removeUrlFromTextarea(url){
  $('#urls').value=$('#urls').value.split(/\\n/).filter(line=>line.trim()!==url).join('\\n');
  delete previewCache[url];
  renderPreviews();
}
function renderPreviews(){
  const urls=detectUrls($('#urls').value);
  const container=$('#previews');
  if(!urls.length){container.innerHTML='';return;}
  container.innerHTML=urls.map(u=>{
    const p=previewCache[u];
    let inner;
    if(!p||p==='loading'){
      inner=`<div class="pinfo"><div class="ptitle">${esc(u)}</div><div class="pmeta">${t('preview_loading')}</div></div>`;
    }else if(p==='error'){
      inner=`<div class="pinfo"><div class="ptitle">${esc(u)}</div><div class="pmeta">${t('preview_failed')}</div></div>`;
    }else{
      const dur=p.duration?Math.floor(p.duration/60)+':'+String(Math.floor(p.duration%60)).padStart(2,'0'):'';
      const meta=[p.uploader,dur].filter(Boolean).join(' · ');
      const thumb=p.thumbnail?`<img src="${esc(p.thumbnail)}" loading="lazy">`:'';
      inner=`${thumb}<div class="pinfo"><div class="ptitle">${esc(p.title||u)}</div><div class="pmeta">${esc(meta)}</div></div>`;
    }
    return `<div class="preview">${inner}<span class="premove" data-url="${esc(u)}">✕</span></div>`;
  }).join('');
  container.querySelectorAll('.premove').forEach(el=>{
    el.addEventListener('click',()=>removeUrlFromTextarea(el.getAttribute('data-url')));
  });
}
async function fetchPreview(url){
  previewCache[url]='loading';
  renderPreviews();
  try{
    const r=await fetch('/api/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url})});
    previewCache[url]=r.ok?await r.json():'error';
  }catch(e){previewCache[url]='error';}
  renderPreviews();
}
function onUrlsChanged(){
  clearTimeout(previewTimer);
  previewTimer=setTimeout(()=>{
    const urls=detectUrls($('#urls').value);
    Object.keys(previewCache).forEach(u=>{if(!urls.includes(u))delete previewCache[u];});
    renderPreviews();
    urls.forEach(u=>{if(!(u in previewCache))fetchPreview(u);});
  },500);
}
$('#urls').addEventListener('input',onUrlsChanged);
$('#urls').addEventListener('paste',()=>setTimeout(onUrlsChanged,30));

// ── jobs ─────────────────────────────────────────────────────────────────
let lastJobs=[];
async function submit(){
  const urls=$('#urls').value.split(/\\s+/).map(s=>s.trim()).filter(Boolean);
  if(!urls.length) return;
  $('#go').disabled=true;
  $('#submitErr').textContent='';
  try{
    const r=await fetch('/api/jobs',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({urls,format:$('#fmt').value,convert:$('#conv').value,convert_mode:$('#cmode').value,captions:$('#caps').checked,watermark:$('#wm').checked,watermark_pos:$('#wmpos').value,burn_captions:$('#burncc').checked,strip_metadata:$('#stripmeta').checked,smart_auto:$('#smartauto').checked,smart_moving:$('#smartmoving').checked,expand_playlist:$('#expandpl').checked,trim_start:$('#trimstart').value,trim_end:$('#trimend').value})});
    if(!r.ok){
      const d=await r.json().catch(()=>({}));
      $('#submitErr').textContent=d.error||'Something went wrong. Please try again.';
      return;
    }
    $('#urls').value='';
    $('#trimstart').value='';
    $('#trimend').value='';
    previewCache={};
    renderPreviews();
  }finally{$('#go').disabled=false;}
  poll();
}
function metaLine(m){if(!m)return'';const p=[];if(m.uploader)p.push(esc(m.uploader));
  if(m.view_count)p.push(esc(m.view_count.toLocaleString())+' '+t('views'));
  if(m.upload_date)p.push(esc(m.upload_date));return p.join(' · ');}

// ── batch export ─────────────────────────────────────────────────────────
let selectedForExport=new Set();
function toggleSelect(id,checked){
  if(checked) selectedForExport.add(id); else selectedForExport.delete(id);
  renderExportBar();
}
function renderExportBar(){
  const bar=$('#exportBar');
  if(selectedForExport.size===0){bar.style.display='none';bar.innerHTML='';return;}
  bar.style.display='flex';
  bar.innerHTML=`<span class="st">${selectedForExport.size} ${t('selected')}</span>
    <button class="btn ghost" id="clearSel" style="margin-left:8px">${t('clear_selection')}</button>
    <button class="btn" id="exportBtn">${t('export_zip')}</button>`;
  $('#clearSel').addEventListener('click',()=>{selectedForExport.clear();render(lastJobs);renderExportBar();});
  $('#exportBtn').addEventListener('click',doExport);
}
async function doExport(){
  const ids=[...selectedForExport];
  if(!ids.length) return;
  const btn=$('#exportBtn');
  if(btn) btn.disabled=true;
  try{
    const r=await fetch('/api/export',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({job_ids:ids})});
    if(!r.ok){
      const d=await r.json().catch(()=>({}));
      alert(d.error||'Export failed.');
      return;
    }
    const blob=await r.blob();
    const url=URL.createObjectURL(blob);
    const a=document.createElement('a');
    a.href=url;a.download='export.zip';
    document.body.appendChild(a);a.click();a.remove();
    URL.revokeObjectURL(url);
    selectedForExport.clear();
    poll();
  }finally{
    renderExportBar();
  }
}

function render(list){
  $('#jobs').innerHTML=list.map(j=>{
    const cls=j.status==='done'?'done':j.status==='error'?'error':'';
    const pct=Math.round(j.progress||0);
    const title=j.filename?esc(j.filename):(j.status==='done'?(j.photos&&j.photos.length?j.photos.length+' '+t('photo')+'(s)':t('done_label')):t('fetching'));
    const canExport=j.status==='done'&&(j.filename||(j.photos&&j.photos.length));
    const checkbox=canExport?`<label style="display:flex;align-items:center;gap:4px;font-size:11px;color:var(--muted)"><input type="checkbox" style="width:auto" ${selectedForExport.has(j.id)?'checked':''} onchange="toggleSelect('${j.id}',this.checked)"> ${t('select_export')}</label>`:'';
    return `<div class="job">
      <div class="t">${title}</div>
      <div class="u">${esc(j.url||'')}</div>
      ${metaLine(j.meta)?`<div class="meta">${metaLine(j.meta)}</div>`:''}
      <div class="bar ${cls}"><i style="width:${pct}%"></i></div>
      <div class="controls" style="justify-content:space-between;margin-top:2px">
        <span class="st ${j.status}">${j.status}${(j.status==='downloading'||j.status==='queued')?' · '+pct+'%':''}${j.size?' · '+fmtSize(j.size):''}</span>
        <div style="display:flex;align-items:center;gap:10px">
          ${checkbox}
          <button class="btn ghost" style="padding:5px 10px;font-size:12px;margin-left:0" onclick="del('${j.id}')">${t('remove')}</button>
        </div>
      </div>
      ${j.error?`<div class="err">${esc(j.error)}</div>`:''}
      ${j.status==='done'?doneExtra(j):''}
    </div>`;}).join('');
}
function subLabel(s){const p=s.split('.');return p.length>=2?p[p.length-2]:'srt';}
function copyDesc(el){navigator.clipboard.writeText(el.getAttribute('data-desc')||'');const prevText=el.textContent;el.textContent=t('copied');setTimeout(()=>el.textContent=prevText,1200);}
function doneExtra(j){
  const m=j.meta||{};
  const save=j.filename?`<div><a class="dl" href="/api/jobs/${j.id}/file">${isAppleMobileForSave() ? 'Save to iPhone' : t('save_file')}</a>${isAppleMobileForSave() ? '<div style="font-size:12px;opacity:.8;margin:5px 0 9px">Saved files appear in your browser downloads. Open the video in Files, tap Share, then Save Video if available.</div>' : ''}</div>`:'';
  const photos=(j.photos&&j.photos.length)?`<div class="subrow">${t('photos_prefix')} ${j.photos.map((p,i)=>`<a class="subdl" href="/api/jobs/${j.id}/photo/${i}">${t('photo')} ${i+1}</a>`).join('')}</div>`:'';
  const tags=(m.hashtags&&m.hashtags.length)?`<div class="tags">${m.hashtags.map(h=>'#'+esc(h)).join(' ')}</div>`:'';
  const subs=(j.subs&&j.subs.length)?`<div class="subrow">${t('captions_prefix')} ${j.subs.map((s,i)=>`<a class="subdl" href="/api/jobs/${j.id}/sub/${i}">${esc(subLabel(s))}</a>`).join('')}</div>`:'';
  const dup=(j.duplicate&&j.duplicate.title)?`<div class="meta" style="color:var(--accent)">${t('duplicate_note')} "${esc(j.duplicate.title)}"${j.duplicate.uploader?' ('+esc(j.duplicate.uploader)+')':''}</div>`:'';
  const desc=m.description?`<div style="margin-top:7px"><span class="subdl" data-desc="${esc(m.description)}" onclick="copyDesc(this)">${t('copy_desc')}</span></div>`:'';
  return save+photos+tags+subs+dup+desc;
}
async function del(id){await fetch('/api/jobs/'+id+'/delete',{method:'POST'});poll();}
let autoDownloaded=new Set();
/* FVD_IOS_SAVE_V1: iPhone uses manual Save to avoid duplicate downloads. */
function isAppleMobileForSave(){return /iPad|iPhone|iPod/.test(navigator.userAgent)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1);}
function maybeAutoDownload(list){
  if (isAppleMobileForSave()) return;

  for(const j of list){
    if(j.status==='done'&&j.filename&&!autoDownloaded.has(j.id)){
      autoDownloaded.add(j.id);
      const a=document.createElement('a');
      a.href='/api/jobs/'+j.id+'/file';
      a.download=j.filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
    }
  }
}
async function poll(){
  try{const r=await fetch('/api/jobs');
    const d=await r.json();lastJobs=d.jobs||[];render(lastJobs);
    maybeAutoDownload(lastJobs);
    if(lastJobs.some(j=>['downloading','queued','converting','retrying','watermarking','packaging','captioning','cleaning'].includes(j.status))) setTimeout(poll,1500);
  }catch(e){setTimeout(poll,3000);}
}
async function search(){
  const sort=$('#libsort').value;
  const r=await fetch('/api/library?sort='+encodeURIComponent(sort)+'&q='+encodeURIComponent($('#q').value));
  const d=await r.json();
  $('#lib').innerHTML=(d.items||[]).map(it=>`<div class="libitem">
    <div>${esc(it.title||it.filename||'—')}</div>
    <div class="m">${[esc(it.uploader||''),esc(it.upload_date||''),it.view_count?esc(it.view_count.toLocaleString())+' '+t('views'):'',fmtSize(it.size)].filter(Boolean).join(' · ')}</div>
  </div>`).join('')||`<span>${t('lib_empty')}</span>`;
}
async function loadHashtagSuggestions(){
  try{
    const r=await fetch('/api/library/hashtags?limit=15');
    const d=await r.json();
    const tags=d.hashtags||[];
    if(!tags.length){$('#hashtagSuggest').innerHTML='';return;}
    $('#hashtagSuggest').innerHTML=`<div style="margin-bottom:4px">${t('hashtags_heading')}</div>`+
      tags.map(h=>`<span class="subdl" style="cursor:default;margin:3px 4px 0 0">#${esc(h.tag)} · ${h.count}</span>`).join('');
  }catch(e){}
}
function doLibraryExport(){
  const sort=$('#libsort').value;
  window.location.href='/api/library/export?sort='+encodeURIComponent(sort);
}
$('#go').addEventListener('click',submit);
$('#search').addEventListener('click',search);
$('#exportLib').addEventListener('click',doLibraryExport);
applyLanguage();
loadHashtagSuggestions();
poll();
</script>
</body></html>"""

app.register_blueprint(media_tools_bp)
app.register_blueprint(seo_pages)
init_studio(app)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000)
