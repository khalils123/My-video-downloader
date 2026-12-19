#!/usr/bin/env python3
"""Prepare legacy hook configuration only; never invoke gate or deployment hooks.
Run using /opt/fastvideos/control/.venv/bin/python as root.
"""
import ast
import hashlib
import json
import os
from pathlib import Path
import pwd
import shlex
import socket
import stat
import subprocess
import tempfile
from redis import Redis
from rq import Queue
from rq.registry import DeferredJobRegistry, ScheduledJobRegistry, StartedJobRegistry

UNITS = ('vidapp.service', 'vidapp-worker@1.service', 'vidapp-worker@2.service')
CONTROL = Path('/opt/fastvideos/control')
STAGE = 'initial checks'
CONFIG = Path('/etc/fastvideos/release-hooks.json')


def run(argv):
    return subprocess.run(argv, check=True, capture_output=True, timeout=30).stdout


def protected(path):
    path = Path(path)
    for item in (path, *path.parents):
        mode = item.lstat()
        if stat.S_ISLNK(mode.st_mode) or mode.st_uid != 0 or mode.st_mode & 0o022:
            raise ValueError('Unprotected operator path')


def source_contract(source):
    # Inspect syntax, never import the application (imports may publish jobs).
    tree = ast.parse(source)
    expected = {
        'REDIS_HOST': 'os.environ.get("REDIS_HOST", "localhost")',
        'REDIS_PORT': 'int(os.environ.get("REDIS_PORT", "6379"))',
        'REDIS_DB': 'int(os.environ.get("REDIS_DB", "0"))',
        'RQ_QUEUE_NAME': 'os.environ.get("RQ_QUEUE_NAME", "video-downloader")',
        'rq_redis_conn': 'redis_lib.Redis(host=REDIS_HOST, port=REDIS_PORT, db=REDIS_DB, decode_responses=False)',
        'job_queue': 'Queue(RQ_QUEUE_NAME, connection=rq_redis_conn)',
    }
    for name, expression in expected.items():
        stores = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Store)]
        assignments = [n for n in tree.body if isinstance(n, ast.Assign) and len(n.targets) == 1
                       and isinstance(n.targets[0], ast.Name) and n.targets[0].id == name]
        if len(stores) != 1 or len(assignments) != 1 or ast.dump(assignments[0].value) != ast.dump(ast.parse(expression, mode='eval').body):
            raise ValueError('Publisher source contract differs; private review required')


def endpoint(environment):
    # Matches the legacy app's separate Redis/RQ connection, without importing app.
    if any(environment.get(key) for key in ('REDIS_URL', 'RQ_REDIS_URL', 'REDIS_PASSWORD')):
        raise ValueError('Nonstandard Redis configuration needs private review')
    host = environment.get('REDIS_HOST', 'localhost')
    if host not in ('localhost', '127.0.0.1', '::1'):
        raise ValueError('Local Redis required')
    port, database = int(environment.get('REDIS_PORT', '6379')), int(environment.get('REDIS_DB', '0'))
    if not 1 <= port <= 65535 or not 0 <= database <= 1024:
        raise ValueError('Invalid Redis configuration')
    name = environment.get('RQ_QUEUE_NAME', 'video-downloader')
    if not name or len(name) > 200:
        raise ValueError('Invalid queue name')
    return host, port, database, name


def environment_for(pid):
    return {key.decode(): value.decode() for key, value in
            (item.split(b'=', 1) for item in Path(f'/proc/{pid}/environ').read_bytes().split(b'\0') if b'=' in item)}


def queue_state(connection, name, expected_pids):
    # Worker.all() can remove stale registrations. Read hashes directly instead.
    workers = []
    for key in connection.smembers('rq:workers'):
        row = connection.hgetall(key)
        if not row:  # Preserve stale registration; this is not a cleanup task.
            continue
        data = {k.decode(): v.decode() for k, v in row.items()}
        pid = int(data.get('pid') or 0)
        if pid in expected_pids and data.get('hostname') == socket.gethostname():
            workers.append(data)
    if {int(worker['pid']) for worker in workers} != set(expected_pids) or len(workers) != len(expected_pids):
        raise ValueError('RQ worker PID metadata does not match systemd workers')
    if any(worker.get('queues', '').split(',') != [name] for worker in workers):
        raise ValueError('Worker queue configuration requires review')
    queue = Queue(name, connection=connection)
    counts = {'queued': queue.count}
    for label, registry in (('started', StartedJobRegistry), ('scheduled', ScheduledJobRegistry),
                            ('deferred', DeferredJobRegistry)):
        counts[label] = registry(queue=queue).get_job_count(cleanup=False)
    counts['workers_with_current_job'] = sum(bool(w.get('current_job')) for w in workers)
    return counts



class MediaValidationError(ValueError):
    """Messages contain fixed diagnostic codes only, never environment values."""


def secure_resolution_path(path):
    # Permit root-controlled Ubuntu usr-merge aliases, but inspect both the
    # lexical route and resolved route. Protect absent PATH entries' parents
    # too: an unprivileged user must not be able to insert an executable later.
    path = Path(path)
    for item in (path, *path.parents):
        try:
            metadata = item.lstat()
        except FileNotFoundError:
            continue
        if metadata.st_uid != 0 or (not stat.S_ISLNK(metadata.st_mode) and metadata.st_mode & 0o022):
            raise MediaValidationError('UNTRUSTED_MEDIA_SEARCH_PATH')
        try:
            protected(item.resolve(strict=True))
        except (OSError, ValueError):
            raise MediaValidationError('UNTRUSTED_MEDIA_RESOLVED_PATH') from None


def verify_media(settings, environments, media_dir=Path('/usr/bin'), venv_bin=Path('/opt/vidapp/venv/bin')):
    for name in ('ffmpeg', 'ffprobe'):
        binary = media_dir / name
        secure_resolution_path(binary)
        approved = binary.resolve(strict=True)
        if not approved.is_file() or not os.access(approved, os.X_OK):
            raise MediaValidationError('APPROVED_BINARY_NOT_EXECUTABLE_' + name)
        digest = hashlib.sha256(approved.read_bytes()).hexdigest()
        expected = settings.get('media_sha256', {}).get(name)
        if not isinstance(expected, str) or len(expected) != 64 or any(c not in '0123456789abcdef' for c in expected):
            raise MediaValidationError('APPROVED_HASH_MISSING_OR_INVALID_' + name)
        if expected != digest:
            raise MediaValidationError('APPROVED_HASH_MISMATCH_' + name)
        for env in environments.values():
            entries = env.get('PATH', '').split(':')
            if any(not item.startswith('/') for item in entries):
                raise MediaValidationError('PATH_EMPTY_OR_RELATIVE_ENTRY_' + name)
            found = None
            for entry in entries:
                secure_resolution_path(entry)
                candidate = Path(entry) / name
                # Refuse dangling links and unsafe candidates even if root
                # would skip them. This must remain safe for the service user.
                if candidate.exists() or candidate.is_symlink():
                    secure_resolution_path(candidate)
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    found = candidate.resolve(strict=True)
                    break
            if found != approved:
                raise MediaValidationError('PATH_RESOLVES_UNAPPROVED_BINARY_' + name)
        shadow = venv_bin / name
        if shadow.exists() or shadow.is_symlink():
            secure_resolution_path(shadow)
            if shadow.resolve(strict=True) != approved:
                raise MediaValidationError('VENV_SHADOWS_APPROVED_BINARY_' + name)


def preparation_snapshot():
    """Metadata only; no secret values, no restoration or deletions."""
    return {
        'config_digest': hashlib.sha256(CONFIG.read_bytes()).hexdigest(),
        'private_state_count': len(list(CONTROL.glob('legacy-hooks-*'))),
        'canonical_gate_exists': os.path.lexists('/var/lib/fastvideos-release/maintenance'),
    }


def generate_fixture():
    fixture = run(['runuser', '-u', 'vidapp', '--', '/usr/bin/ffmpeg', '-nostdin', '-v', 'error',
        '-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=24', '-f', 'lavfi', '-i',
        'sine=frequency=440:sample_rate=44100', '-t', '2', '-threads', '1', '-c:v', 'libx264',
        '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-movflags',
        'frag_keyframe+empty_moov', '-f', 'mp4', 'pipe:1'])
    if not 0 < len(fixture) <= 2 * 1024**2:
        raise ValueError('Fixture size invalid')
    return fixture


def atomic_config(content):
    fd, temporary = tempfile.mkstemp(prefix='.legacy-hooks-', dir=CONFIG.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, CONFIG)
    finally:
        Path(temporary).unlink(missing_ok=True)


def rollback(directory):
    protected(CONFIG)
    state = Path(directory)
    protected(state)
    if state.parent != CONTROL or not state.name.startswith('legacy-hooks-'):
        raise ValueError('Unexpected preparation state path')
    for name in ('original.json', 'configured.json'):
        protected(state / name)
    if CONFIG.read_bytes() != (state / 'configured.json').read_bytes():
        raise ValueError('Configuration changed since preparation; preserve newer edits')
    atomic_config((state / 'original.json').read_bytes())
    print('CONFIGURATION_ROLLED_BACK; fixture and backups retained; services unchanged')


def prepare():
    if os.geteuid() != 0:
        raise ValueError('Root required')
    global STAGE
    os.umask(0o077)
    protected(CONFIG)
    if stat.S_IMODE(CONFIG.stat().st_mode) != 0o600:
        raise ValueError('Configuration must be mode 600')
    original = CONFIG.read_bytes()
    settings = json.loads(original)
    for filename in ('vidapp_release_hooks.py', 'vidapp_release_preflight.py', 'vidapp_private_canary.py'):
        protected(CONTROL / filename)
    protected(CONTROL)
    protected(CONTROL / '.venv/bin')
    protected(CONTROL / 'hooks')
    protected((CONTROL / '.venv/bin/python').resolve(strict=True))
    # Do not weaken the existing immutable-release preflight or replace helpers.
    STAGE = 'publisher source contract'
    source_contract(Path('/opt/vidapp/app.py').read_text())
    worker_tree = ast.parse(Path('/opt/vidapp/worker.py').read_text())
    expected_worker = ast.parse('from rq import Worker\nfrom app import job_queue, rq_redis_conn\nif __name__ == "__main__":\n    Worker([job_queue], connection=rq_redis_conn).work()')
    substantive = [n for n in worker_tree.body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))
                   and not (isinstance(n, ast.Import) and [a.name for a in n.names] == ['os'])
                   and not (isinstance(n, ast.Assign) and ast.unparse(n) == "os.environ['VIDCAPTURE_WORKER'] = '1'")]
    if [ast.dump(n) for n in substantive] != [ast.dump(n) for n in expected_worker.body]:
        raise ValueError('Worker source contract differs; private review required')
    STAGE = 'effective process identity and queue settings'
    account = pwd.getpwnam('vidapp')
    pids, environments = {}, {}
    for unit in UNITS:
        props = dict(line.split('=', 1) for line in run(['systemctl', 'show', unit,
            '-p', 'User', '-p', 'MainPID', '-p', 'WorkingDirectory', '-p', 'ActiveState']).decode().splitlines() if '=' in line)
        if props.get('User') != 'vidapp' or props.get('ActiveState') != 'active' or props.get('WorkingDirectory') != '/opt/vidapp':
            raise ValueError('Unexpected service configuration')
        pid = int(props['MainPID'])
        status = Path(f'/proc/{pid}/status').read_text()
        uid_line = next(line for line in status.splitlines() if line.startswith('Uid:'))
        if any(int(value) != account.pw_uid for value in uid_line.split()[1:]):
            raise ValueError('Unexpected process identity')
        environments[unit] = environment_for(pid)
        pids[unit] = pid
    endpoints = [endpoint(environments[unit]) for unit in UNITS]
    if len(set(endpoints)) != 1 or endpoints[0][1:] != (6379, 0, 'video-downloader'):
        raise ValueError('Publisher and worker endpoints do not match legacy scope')
    # Gunicorn child processes publish jobs; inspect their effective environment too.
    publisher_pids = Path(f'/proc/{pids[UNITS[0]]}/task/{pids[UNITS[0]]}/children').read_text().split()
    if not publisher_pids:
        raise ValueError('No live Gunicorn publishers found')
    for pid in publisher_pids:
        child_environment = environment_for(int(pid))
        environments['publisher-' + pid] = child_environment
        if endpoint(child_environment) != endpoints[0]:
            raise ValueError('Gunicorn publisher queue differs')
    host, port, database, name = endpoints[0]
    STAGE = 'Redis registrations and worker metadata'
    with Redis(host=host, port=port, db=database, socket_timeout=3, socket_connect_timeout=3) as connection:
        if b'rq:queue:video-downloader' not in connection.smembers('rq:queues'):
            raise ValueError('Expected queue is not registered')
        counts = queue_state(connection, name, [pids[u] for u in UNITS[1:]])
    with Redis(host=host, port=port, db=1, socket_timeout=3, socket_connect_timeout=3) as connection:
        if connection.smembers('rq:queues'):
            raise ValueError('DB1 queue registrations require review')
    STAGE = 'approved media hashes and effective PATH'
    verify_media(settings, environments)
    STAGE = 'gate location and disk reserve'
    gate = Path(settings.get('gate', '/var/lib/fastvideos-release/maintenance'))
    if not gate.is_absolute() or gate.exists() or gate.is_symlink():
        raise ValueError('Gate must be absolute and absent')
    if not gate.parent.exists() and gate.parent == Path('/var/lib/fastvideos-release'):
        protected(gate.parent.parent)
        gate.parent.mkdir(mode=0o755)
    protected(gate.parent)
    # Future directories remain absent. Disk checks use their existing ancestor.
    disk_paths = ['/opt/fastvideos', '/var/lib/vidcapture', '/root/fastvideos-backups']
    import shutil
    if settings.get('min_free_gib', 4) < 4:
        raise ValueError('Do not lower the deployment reserve below four GiB')
    for item in disk_paths:
        if shutil.disk_usage(item).free < settings.get('min_free_gib', 4) * 1024**3:
            raise ValueError('Insufficient reserve on required filesystem')
    # The fixture is generated unprivileged, without uploading or publishing work.
    STAGE = 'fixture generation'
    fixture = generate_fixture()
    state = Path(tempfile.mkdtemp(prefix='legacy-hooks-', dir=CONTROL))
    (state / 'original.json').write_bytes(original)
    (state / 'canary.mp4').write_bytes(fixture)
    settings.update(gate=str(gate), nginx_test=['/usr/sbin/nginx', '-t'], drain_seconds=1200,
        units=list(UNITS), queues=[{'name': 'video-downloader',
        'redis_url': f'redis://{("[::1]" if host == "::1" else host)}:6379/0'}],
        media_bin_dir='/usr/bin', current='/opt/fastvideos/current',
        disk_paths=disk_paths, canary_fixture=str(state / 'canary.mp4'),
        canary_origin='http://127.0.0.1:8000',
        verify_release=[str(CONTROL / '.venv/bin/python'), str(CONTROL / 'vidapp_release_preflight.py')],
        smoke=[str(CONTROL / '.venv/bin/python'), str(CONTROL / 'vidapp_private_canary.py')])
    settings.pop('baseline_inactive_units', None)
    STAGE = 'canary authentication configuration'
    env = environments[UNITS[0]]
    user, password = env.get('SITE_USER', '').strip(), env.get('SITE_PASSWORD', '').strip()
    if bool(user) != bool(password):
        raise ValueError('Incomplete site authentication')
    if user and password:
        settings['canary_auth'] = [user, password]
    elif env.get('MEDIA_TOOLS_PASSWORD', ''):
        settings['canary_auth'] = ['media', env['MEDIA_TOOLS_PASSWORD']]
    # Preserve preconfigured canary credentials when not derivable from environment.
    if not settings.get('canary_auth'):
        raise ValueError('Canary authentication requires private configuration')
    proposed = json.dumps(settings, indent=2).encode() + b'\n'
    (state / 'configured.json').write_bytes(proposed)
    STAGE = 'fixture validation'
    probe = json.loads(run(['/usr/bin/ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(state / 'canary.mp4')]))
    if not {'video', 'audio'}.issubset({s['codec_type'] for s in probe['streams']}):
        raise ValueError('Fixture streams invalid')
    # Compare before replacing to avoid overwriting a concurrent operator edit.
    if CONFIG.read_bytes() != original:
        raise ValueError('Configuration changed during preparation')
    STAGE = 'atomic configuration installation'
    atomic_config(proposed)
    print(json.dumps({'status': 'LEGACY_CONFIGURATION_PREPARED', 'units': list(UNITS),
        'queue': 'video-downloader', 'database': 0, 'queue_snapshot': counts,
        'private_backup': str(state / 'original.json'),
        'deployment_preflight': 'BLOCKED: legacy layout; immutable releases not prepared',
        'publisher_processes_checked': len(publisher_pids),
        'not_validated': ['HTTP canary authentication and processing', 'Nginx gate wiring',
                          'other publishers outside the three inspected services'],
        'gate_activated': False, 'services_restarted': False}, indent=2))


if __name__ == '__main__':
    try:
        import sys
        if len(sys.argv) == 3 and sys.argv[1] == '--rollback':
            if os.geteuid() != 0:
                raise ValueError('Root required')
            rollback(sys.argv[2])
        elif len(sys.argv) == 1:
            before = preparation_snapshot()
            print(json.dumps({'existing_preparation_state_count': before['private_state_count'],
                              'canonical_gate_exists': before['canonical_gate_exists']}))
            try:
                prepare()
            finally:
                after = preparation_snapshot()
                print(json.dumps({'configuration_changed_this_run': before['config_digest'] != after['config_digest'],
                                  'new_preparation_state_count': after['private_state_count'] - before['private_state_count'],
                                  'canonical_gate_changed_this_run': before['canonical_gate_exists'] != after['canonical_gate_exists']}))
        else:
            raise ValueError('Usage: prepare_legacy_hooks.py [--rollback STATE_DIRECTORY]')
    except Exception as error:
        # Never print process environment, protected JSON, Redis URLs or subprocess output.
        detail = str(error) if isinstance(error, MediaValidationError) else type(error).__name__
        print('Legacy hook preparation refused at ' + STAGE + ': ' + detail)
        raise SystemExit(1)
