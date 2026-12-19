"""Optional authenticated media-tools Flask blueprint, processed by existing Redis/RQ workers.

Requires Flask, rq, ffmpeg/ffprobe; optional whisper, argostranslate, Real-ESRGAN.
Does not modify the main downloader's job logic.
"""
import hmac
import json
import logging
import math
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path

from flask import Blueprint, Response, abort, current_app, jsonify, request, send_file

from rq.job import Callback

from studio.media import run

bp = Blueprint('media_tools', __name__, url_prefix='/tools')
ROOT = Path(os.environ.get('MEDIA_TOOLS_DIR', '/var/lib/vidcapture/media_tools')).resolve()
LIMIT = min(max(int(os.environ.get('MEDIA_TOOLS_MAX_MB', '100')), 1), 250) * 1024 * 1024
LIFETIME = 60 * 60
ALLOWED = {'.mp4', '.mov', '.mkv', '.webm', '.m4v', '.avi', '.mp3', '.wav', '.m4a', '.flac'}
# Keep untrusted uploads on local, self-contained demuxers. The MOV demuxer
# defaults to disabled external data references. Its private options are rejected
# by other demuxers, so do not pass them to every input.
INPUT_OPTIONS = [
    '-protocol_whitelist', 'file,pipe',
    '-format_whitelist', 'mov,matroska,webm,avi,mp3,wav,flac',
]
TASK_ID = re.compile(r'^[a-f0-9]{32}$')


def _authorize():
    # Reuse the site's shared Basic Auth credentials if enabled; two Basic
    # Auth realms on the same origin cannot be used independently by browsers.
    site_user, site_password = os.environ.get('SITE_USER', '').strip(), os.environ.get('SITE_PASSWORD', '').strip()
    password = site_password if site_user and site_password else os.environ.get('MEDIA_TOOLS_PASSWORD', '')
    username = site_user if site_user and site_password else 'media'
    if not password:
        return Response('Media tools are disabled until MEDIA_TOOLS_PASSWORD is configured.', status=503)
    auth = request.authorization
    if not auth or not (
        hmac.compare_digest((auth.username or '').encode(), username.encode())
        and hmac.compare_digest((auth.password or '').encode(), password.encode())
    ):
        return Response('Private workspace: authenticate as media.', 401, {'WWW-Authenticate': 'Basic realm="Media tools"'})
    return None


@bp.before_request
def check_auth():
    if os.getenv('MEDIA_TOOLS_REQUIRE_AUTH', '0') == '1':
        denied = _authorize()
        if denied is not None:
            return denied
    if request.method == 'POST':
        # Flask >=3.1 supports a per-request limit, leaving the existing
        # downloader's 1MB JSON limit unchanged.
        request.max_content_length = LIMIT + 1024 * 1024
        if request.content_length is not None and request.content_length > LIMIT + 1024 * 1024:
            return jsonify(error='Upload too large'), 413


def _task_dir(task_id):
    if not TASK_ID.fullmatch(task_id):
        abort(404)
    folder = ROOT / task_id
    if folder.is_symlink():
        abort(404)
    return folder


def _state(task_dir, **updates):
    path = task_dir / 'state.json'
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = {}
    data.update(updates)
    tmp = task_dir / ('state.' + secrets.token_hex(6) + '.tmp')
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


def _ffmpeg(args, timeout=600):
    args = list(args)
    input_index = args.index('-i')
    threads = str(max(1, min(4, int(os.getenv('FFMPEG_THREADS', '2')))))
    args[input_index:input_index] = ['-threads', threads, *INPUT_OPTIONS]
    cmd = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-y',
           '-filter_threads', threads, '-filter_complex_threads', threads]
    run([*cmd, *args[:-1], '-threads', threads, args[-1]], timeout=timeout)


def _probe(source):
    try:
        result = run(['ffprobe', '-v', 'error', *INPUT_OPTIONS,
                      '-show_entries', 'stream=codec_type', '-of', 'json',
                      str(source)], timeout=25)
    except ValueError as exc:
        raise ValueError('File is not recognized as playable media') from exc
    streams = [s.get('codec_type') for s in json.loads(result.stdout).get('streams', [])]
    if not any(s in ('audio', 'video') for s in streams):
        raise ValueError('No playable audio or video stream')
    return streams


def _int(value, minimum, maximum, default):
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return min(max(n, minimum), maximum)


def _float(value, minimum, maximum, default):
    try:
        n = float(value)
    except (TypeError, ValueError):
        n = default
    return min(max(n, minimum), maximum) if math.isfinite(n) else default


def cleanup_old(now=None):
    if not ROOT.is_dir():
        return
    if now is None:
        now = time.time()
    for path in ROOT.iterdir():
        if not path.is_symlink() and path.is_dir() and TASK_ID.fullmatch(path.name):
            try:
                state_path = path / 'state.json'
                if state_path.is_symlink() or now - path.stat().st_mtime <= LIFETIME:
                    continue
                state = json.loads(state_path.read_text())
                if state.get('status') in ('done', 'error'):
                    shutil.rmtree(path)
            except (OSError, ValueError):
                continue


def _translate_srt(source, destination, target):
    try:
        from argostranslate import translate
    except ImportError:
        raise RuntimeError('Install argostranslate and a translation language pack to enable subtitle translation')
    languages = translate.get_installed_languages()
    origin = next((x for x in languages if x.code == 'en'), None)
    dest = next((x for x in languages if x.code == target), None)
    if not origin or not dest:
        raise RuntimeError(f'English-to-{target} translation pack is not installed')
    translator = origin.get_translation(dest)
    if not translator:
        raise RuntimeError(f'English-to-{target} translation pack is not available')
    lines = source.read_text().splitlines()
    output = []
    for line in lines:
        if not line.strip() or line.strip().isdigit() or '-->' in line:
            output.append(line)
        else:
            output.append(translator.translate(line))
    destination.write_text('\n'.join(output) + '\n')


def run_media_task(task_id, operation, options, streams=None):
    """Importable RQ job; deliberately only accepts task ID, never arbitrary paths."""
    task_dir = _task_dir(task_id)
    if not task_dir.exists():
        return
    source = next((p for p in task_dir.iterdir() if p.stem == 'input' and p.suffix in ALLOWED and p.is_file() and not p.is_symlink()), None)
    if source is None:
        _state(task_dir, status='error', error='Missing input file')
        return
    _state(task_dir, status='running')
    try:
        if streams is None:  # Existing RQ payloads have three arguments.
            streams = _probe(source)
        video = 'video' in streams
        if operation in ('edit', 'compress', 'enhance', 'ai_enhance', 'thumbnail', 'gif') and not video:
            raise ValueError('This operation requires a video file')
        out = task_dir / 'output.mp4'
        common = ['-map_metadata', '-1', '-map_chapters', '-1']
        if operation == 'edit':
            start = _float(options.get('start'), 0, 7200, 0)
            duration = _float(options.get('duration'), 1, 1800, 30)
            speed = _float(options.get('speed'), 0.5, 2, 1)
            rotate = options.get('rotate', '0')
            filt = [f'trim=duration={duration}', f'setpts=(PTS-STARTPTS)/{speed}']
            if rotate == '90':
                filt.append('transpose=1')
            elif rotate == '180':
                filt.append('hflip,vflip')
            elif rotate == '270':
                filt.append('transpose=2')
            filt.append('scale=trunc(iw/2)*2:trunc(ih/2)*2')
            args = ['-ss', str(start), '-i', str(source), '-vf', ','.join(filt),
                    '-af', f'atrim=duration={duration},asetpts=PTS-STARTPTS,atempo={speed}',
                    '-t', str(duration / speed), '-fps_mode', 'vfr', '-c:v', 'libx264',
                    '-preset', 'veryfast', '-crf', '23', '-c:a', 'aac'] + common + [str(out)]
        elif operation == 'compress':
            crf = _int(options.get('crf'), 22, 35, 28)
            args = ['-i', str(source), '-map', '0:v:0', '-map', '0:a?', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', str(crf), '-c:a', 'aac', '-b:a', '96k'] + common + [str(out)]
        elif operation == 'convert':
            fmt = options.get('format') or 'mp4'
            if fmt not in ('mp4', 'webm', 'mkv', 'mp3', 'wav', 'm4a'):
                raise ValueError('Unsupported output format')
            out = task_dir / ('output.' + fmt)
            if fmt == 'webm':
                args = ['-i', str(source), '-c:v', 'libvpx-vp9', '-deadline', 'realtime', '-cpu-used', '5', '-b:v', '1M', '-c:a', 'libopus'] + common + [str(out)]
            elif fmt in ('mp3', 'wav', 'm4a'):
                codec = {'mp3': 'libmp3lame', 'wav': 'pcm_s16le', 'm4a': 'aac'}[fmt]
                args = ['-i', str(source), '-vn', '-c:a', codec] + common + [str(out)]
            else:
                args = ['-i', str(source), '-map', '0:v?', '-map', '0:a?', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-c:a', 'aac'] + common + [str(out)]
        elif operation == 'enhance':
            args = ['-i', str(source), '-vf', 'hqdn3d=2:1.5:3:3,eq=contrast=1.05:brightness=0.01,unsharp=5:5:0.6', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-c:a', 'aac'] + common + [str(out)]
        elif operation == 'ai_enhance':
            cli = shutil.which('realesrgan-ncnn-vulkan')
            if not cli:
                raise RuntimeError('AI enhancement requires Real-ESRGAN Vulkan executable and model files; not installed')
            # Real-ESRGAN ncnn processes images, not video containers; fail safely until frame-based pipeline exists.
            raise RuntimeError('AI enhancement needs a configured frame-processing/GPU pipeline; this deployment does not include it')
        elif operation == 'denoise':
            out = task_dir / 'output.wav'
            args = ['-i', str(source), '-vn', '-af', 'afftdn=nf=-25', '-c:a', 'pcm_s16le'] + common + [str(out)]
        elif operation == 'thumbnail':
            out = task_dir / 'thumbnail.jpg'
            at = _float(options.get('start'), 0, 7200, 1)
            args = ['-ss', str(at), '-i', str(source), '-frames:v', '1', '-q:v', '3'] + common + [str(out)]
        elif operation == 'gif':
            out = task_dir / 'output.gif'
            at = _float(options.get('start'), 0, 7200, 0)
            duration = _float(options.get('duration'), 1, 20, 4)
            args = ['-ss', str(at), '-t', str(duration), '-i', str(source), '-vf', 'fps=10,scale=480:-1:flags=lanczos', '-loop', '0'] + common + [str(out)]
        elif operation == 'subtitles':
            whisper = shutil.which('whisper')
            if not whisper:
                raise RuntimeError('Whisper CLI is optional and is not installed; install an appropriate model before using subtitles')
            model = os.environ.get('MEDIA_TOOLS_WHISPER_MODEL', 'tiny')
            cmd = [whisper, str(source), '--model', model, '--output_dir', str(task_dir), '--output_format', 'srt', '--language', 'en', '--fp16', 'False']
            run([*cmd, '--threads', os.getenv('FFMPEG_THREADS', '2')], timeout=1200)
            created = list(task_dir.glob('input*.srt'))
            if not created:
                raise RuntimeError('Whisper produced no subtitles')
            out = task_dir / 'output.srt'
            target = options.get('translate', 'none')
            if target in ('es', 'fr', 'de', 'ur'):
                _translate_srt(created[0], out, target)
            else:
                shutil.copyfile(created[0], out)
        else:
            raise ValueError('Unknown operation')
        if operation != 'subtitles':
            _ffmpeg(args)
        if not out.is_file() or out.stat().st_size < 1:
            raise RuntimeError('No output was produced')
        _state(task_dir, status='done', filename=out.name, size=out.stat().st_size)
    except (ValueError, RuntimeError) as exc:
        _state(task_dir, status='error', error=str(exc)[:550])
    except subprocess.TimeoutExpired:
        _state(task_dir, status='error', error='Media processing timed out')
    except Exception:
        logging.getLogger(__name__).exception('Media task %s failed', task_id)
        _state(task_dir, status='error', error='Media processing failed. Check the worker log.')


def media_job_failed(job, _connection, _type, _value, _traceback):
    task_dir = _task_dir(job.args[0])
    if task_dir.is_dir():
        _state(task_dir, status='error', error='Media worker stopped before the task completed')


@bp.after_request
def protect_task_responses(response):
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@bp.get('/')
def page():
    return _PAGE


@bp.post('/api/process')
def process():
    if request.content_length is None:
        return jsonify(error='Content-Length required'), 411
    if request.content_length > LIMIT + 1024 * 1024:
        return jsonify(error='File too large'), 413
    from app import client_ip, job_queue, rate_limited

    try:
        if job_queue.count >= int(os.getenv('MAX_PENDING_DOWNLOADS', '100')):
            return jsonify(error='Media queue is full. Try again later.'), 429
    except Exception:
        current_app.logger.exception('Media queue unavailable')
        return jsonify(error='Unable to queue job; check Redis and worker logs'), 503
    if rate_limited(client_ip(), scope='media'):
        return jsonify(error='Too many media requests. Try again later.'), 429
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    upload = request.files.get('file')
    if not upload or not upload.filename:
        return jsonify(error='Choose a media file'), 400
    ext = Path(upload.filename).suffix.lower()
    if ext not in ALLOWED:
        return jsonify(error='Unsupported media extension'), 400
    operation = request.form.get('operation', 'compress')
    if operation not in ('edit', 'compress', 'convert', 'enhance', 'ai_enhance', 'subtitles', 'denoise', 'thumbnail', 'gif'):
        return jsonify(error='Unsupported tool'), 400
    if shutil.disk_usage(ROOT).free < LIMIT * 3:
        return jsonify(error='Insufficient free disk space'), 507
    task_id = secrets.token_hex(16)
    task_dir = ROOT / task_id
    task_dir.mkdir(mode=0o700, parents=True)
    source = task_dir / ('input' + ext)
    try:
        size = 0
        with source.open('wb') as writer:
            while True:
                block = upload.stream.read(1024 * 1024)
                if not block:
                    break
                size += len(block)
                if size > LIMIT:
                    raise ValueError('File exceeds upload limit')
                writer.write(block)
        if not size:
            raise ValueError('Empty file')
        streams = _probe(source)
        _state(task_dir, status='queued', created=time.time(), operation=operation)
        options = {key: request.form.get(key, '') for key in ('start', 'duration', 'speed', 'rotate', 'crf', 'format', 'translate')}
        job_queue.enqueue(
            run_media_task, task_id, operation, options, streams,
            job_timeout=1300, result_ttl=3600, failure_ttl=3600, on_failure=Callback(media_job_failed),
        )
        return jsonify(id=task_id, status='queued'), 202
    except ValueError as exc:
        shutil.rmtree(task_dir, ignore_errors=True)
        return jsonify(error=str(exc)), 400
    except subprocess.TimeoutExpired:
        shutil.rmtree(task_dir, ignore_errors=True)
        return jsonify(error='Media inspection timed out'), 400
    except Exception:
        shutil.rmtree(task_dir, ignore_errors=True)
        return jsonify(error='Unable to queue job; check Redis and worker logs'), 503


def _read_state(folder):
    path = folder / 'state.json'
    if path.is_symlink():
        abort(404)
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        abort(404)


@bp.get('/api/status/<task_id>')
def status(task_id):
    data = _read_state(_task_dir(task_id))
    if data.get('status') == 'done':
        data['download'] = f'/tools/api/file/{task_id}'
    return jsonify(data)


@bp.get('/api/file/<task_id>')
def download(task_id):
    folder = _task_dir(task_id)
    state = _read_state(folder)
    if state.get('status') != 'done':
        abort(404)
    name = state.get('filename', '')
    if not name or Path(name).name != name:
        abort(404)
    target = folder / name
    if target.is_symlink() or not target.is_file():
        abort(404)
    try:
        return send_file(target, as_attachment=True, download_name=name)
    except FileNotFoundError:
        abort(404)


_PAGE = r'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Private Media Tools</title>
<style>body{font:16px system-ui;background:#101827;color:#f2f5ff;max-width:680px;margin:32px auto;padding:0 18px}h1{font-size:28px}p{line-height:1.5;color:#b9c4d6}.card{background:#1d2a40;padding:22px;border-radius:16px;margin-top:22px}label{display:block;margin-top:16px;font-weight:600}input,select,button{box-sizing:border-box;width:100%;padding:12px;border-radius:10px;margin-top:7px;font-size:16px}input,select{background:#0f192a;color:#fff;border:1px solid #51607c}button{background:#6ca6ff;border:0;color:#08182c;font-weight:700;cursor:pointer}button:disabled{opacity:.55}a{color:#9dc8ff}#message{white-space:pre-wrap;overflow-wrap:anywhere}</style>
<h1>Private media workspace</h1><p>Video editing, compression, conversions, cleanup and optional AI tools. For videos and audio you own or have permission to edit. Files are retained temporarily. Maximum upload: 100 MB by default.</p>
<div class="card"><form id="form"><label>Choose media file<input type="file" name="file" accept="video/*,audio/*" required></label>
<label>Tool<select name="operation" id="operation"><option value="edit">Video editor (trim/speed/rotate)</option><option value="compress">Video compressor</option><option value="convert">Format converter</option><option value="enhance">Enhance (denoise/sharpen — non-AI)</option><option value="ai_enhance">AI upscaling (requires separate GPU setup)</option><option value="subtitles">Whisper subtitles and optional translation</option><option value="denoise">Audio noise removal</option><option value="thumbnail">Thumbnail generator</option><option value="gif">GIF maker</option></select></label>
<label>Start time (seconds)<input type="number" name="start" value="0" min="0" max="7200"></label><label>Duration (seconds)<input type="number" name="duration" value="10" min="1" max="1800"></label><label>Speed<select name="speed"><option>1</option><option>0.5</option><option>1.5</option><option>2</option></select></label><label>Rotate<select name="rotate"><option value="0">No rotation</option><option value="90">90°</option><option value="180">180°</option><option value="270">270°</option></select></label>
<label>Compression quality (CRF: higher = smaller)<input type="number" name="crf" value="28" min="22" max="35"></label><label>Conversion format<select name="format"><option>mp4</option><option>webm</option><option>mkv</option><option>mp3</option><option>wav</option><option>m4a</option></select></label><label>Translate subtitles (requires Argos pack)<select name="translate"><option value="none">No translation</option><option value="ur">Urdu</option><option value="es">Spanish</option><option value="fr">French</option><option value="de">German</option></select></label>
<button type="submit" id="go">Upload and process</button></form><p id="message" role="status"></p><div id="download"></div></div>
<script>const f=document.getElementById('form'),go=document.getElementById('go'),msg=document.getElementById('message'),dl=document.getElementById('download');f.onsubmit=async(e)=>{e.preventDefault();go.disabled=true;dl.textContent='';msg.textContent='Uploading...';try{const r=await fetch('/tools/api/process',{method:'POST',body:new FormData(f)});const data=await r.json();if(!r.ok)throw Error(data.error||'Upload failed');msg.textContent='Queued. Processing...';const id=data.id;const poll=async()=>{const s=await fetch('/tools/api/status/'+id);if(!s.ok)throw Error('Unable to read status');const j=await s.json();msg.textContent='Status: '+j.status+(j.error?' — '+j.error:'');if(j.status==='done'){const a=document.createElement('a');a.href=j.download;a.textContent='Download processed file';dl.replaceChildren(a);go.disabled=false;}else if(j.status==='error'){go.disabled=false;}else{setTimeout(()=>poll().catch(err=>{msg.textContent=err.message;go.disabled=false}),2000)}};await poll()}catch(err){msg.textContent=err.message;go.disabled=false}};</script></html>'''
