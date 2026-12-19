#!/usr/bin/env python3
"""Guarded account-only migration for the reviewed existing three-service VPS fleet."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil
import signal
import stat
import subprocess
import tempfile
import time

from redis import Redis
import requests
from account_migration_ready import UNITS, endpoint, environment_for, queue_state
import pause_media_cleanup as cron
from vidapp_private_canary import run as media_canary

class MigrationError(ValueError):
    pass


SOURCE_COOKIE = Path('/opt/vidapp/cookies.txt')
DATA = Path('/var/lib/vidcapture')
HOME = Path('/var/lib/vidapp-private')
CACHE = Path('/var/cache/vidapp')
ENV = Path('/etc/vidapp-account-migration.env')
DROPINS = [Path('/etc/systemd/system') / (unit + '.d') / 'zz-fastvideos-account-migration.conf' for unit in UNITS]
ENV_TEXT = ('HOME=/var/lib/vidapp-private\nXDG_CACHE_HOME=/var/cache/vidapp\n'
            'HF_HOME=/var/cache/vidapp/huggingface\nTORCH_HOME=/var/cache/vidapp/torch\n'
            'YTDLP_COOKIES_FILE=/var/lib/vidapp-private/cookies.txt\n')
DROPIN_TEXT = '[Service]\nUser=vidapp\nGroup=vidapp\nUMask=0077\nEnvironmentFile=/etc/vidapp-account-migration.env\n'


def command(*argv, timeout=120):
    return subprocess.run(argv, check=True, capture_output=True, text=True, timeout=timeout).stdout


def properties(unit):
    value = command('systemctl', 'show', unit, '-p', 'MainPID', '-p', 'User', '-p', 'ActiveState', '-p', 'DropInPaths', '-p', 'KillMode')
    return dict(line.split('=', 1) for line in value.splitlines() if '=' in line)


def pid(unit):
    return int(properties(unit).get('MainPID') or 0)


def event(stage, **values):
    print(json.dumps({'stage': stage, **values}), flush=True)


def save(state, record):
    temporary = state / 'transaction.next'
    temporary.write_text(json.dumps(record, indent=2) + '\n')
    temporary.chmod(0o600)
    os.replace(temporary, state / 'transaction.json')


def private(path, uid=0):
    if path.is_symlink() or path.stat().st_uid != uid or path.stat().st_mode & 0o077:
        raise MigrationError('Expected private owned path')


def active_cron_state():
    current = cron.read_crontab()
    matches = []
    for directory in Path('/root').glob('fastvideos-cleanup-pause.*'):
        private(directory)
        before, after = directory / 'crontab.before', directory / 'crontab.paused'
        if not before.exists() or not after.exists():
            continue
        private(before)
        private(after)
        if after.read_text() == current and cron.paused_crontab(before.read_text()) == current:
            matches.append(directory)
    if len(matches) != 1 or cron.cleanup_pids():
        raise MigrationError('Need one verified paused cron state and no running cleanup')
    return matches[0]


def connection(record):
    host, port, database, _ = record['queue']
    return Redis(host=host, port=port, db=database, socket_timeout=3, socket_connect_timeout=3)


def drain(record, timeout=120):
    redis = connection(record)
    deadline = time.monotonic() + timeout
    quiet = 0
    try:
        while True:
            workers = [value for unit in UNITS[1:] if (value := pid(unit)) > 0]
            counts = queue_state(redis, record['queue'][3], workers)
            if counts['scheduled'] or counts['deferred']:
                raise MigrationError('Future jobs need a separate quarantine plan')
            quiet = quiet + 1 if not any(counts.values()) and not cron.cleanup_pids() else 0
            if quiet >= 2:
                return
            if time.monotonic() >= deadline:
                raise TimeoutError('Drain timed out without stopping active workers')
            time.sleep(2)
    finally:
        redis.close()


def data_entries():
    if DATA.is_symlink() or not DATA.is_dir():
        raise MigrationError('Unexpected data root')
    device = DATA.stat().st_dev
    entries = [DATA]
    for root, dirs, files in os.walk(DATA, followlinks=False):
        for name in dirs + files:
            path = Path(root) / name
            info = path.lstat()
            if info.st_dev != device or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                raise MigrationError('Data links, mounts or special files require review')
            entries.append(path)
    return entries


def write_new(path, content):
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    with path.open('x') as stream:
        stream.write(content)
    path.chmod(0o600 if path == ENV else 0o644)


def verify_identity(expected_uid, expected_gid, migrated):
    for unit in UNITS:
        value = pid(unit)
        if value <= 0:
            raise MigrationError('Service is inactive')
        status = dict(line.split(':', 1) for line in Path(f'/proc/{value}/status').read_text().splitlines() if ':' in line)
        if any(int(i) != expected_uid for i in status['Uid'].split()) or any(int(i) != expected_gid for i in status['Gid'].split()):
            raise MigrationError('Process identity mismatch')
        if migrated:
            env = environment_for(value)
            for line in ENV_TEXT.splitlines():
                key, wanted = line.split('=', 1)
                if env.get(key) != wanted:
                    raise MigrationError('A later service setting overrides migration paths')


def fixture_for(user, media_path):
    directory = Path(tempfile.mkdtemp(prefix='migration-canary.', dir=HOME))
    os.chown(directory, user.pw_uid, user.pw_gid)
    output = directory / 'canary.mp4'
    executable = shutil.which('ffmpeg', path=media_path)
    if not executable:
        raise MigrationError('Approved runtime media executable is unavailable')
    command('runuser', '-u', 'vidapp', '--', executable, '-hide_banner', '-loglevel', 'error',
            '-nostdin', '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10', '-t', '1',
            '-c:v', 'libx264', '-threads', '1', '-pix_fmt', 'yuv420p', '-an', str(output), timeout=30)
    return output


def original_web_environment():
    value = pid(UNITS[0])
    if value <= 0:
        raise MigrationError('Web must be active before this operation')
    return environment_for(value)


def canary_settings(env, fixture):
    settings = {'canary_origin': 'http://127.0.0.1:8000', 'canary_fixture': str(fixture)}
    site_user, site_password = env.get('SITE_USER', '').strip(), env.get('SITE_PASSWORD', '').strip()
    if site_user and site_password:
        settings['canary_auth'] = [site_user, site_password]
    elif env.get('MEDIA_TOOLS_REQUIRE_AUTH') == '1' and env.get('MEDIA_TOOLS_PASSWORD'):
        settings['canary_auth'] = ['media', env['MEDIA_TOOLS_PASSWORD']]
    return settings


def baseline_health(settings):
    with requests.Session() as session:
        session.trust_env = False
        if settings.get('canary_auth'):
            session.auth = tuple(settings['canary_auth'])
        response = session.get(settings['canary_origin'] + '/healthz', timeout=(3, 10), allow_redirects=False)
        data = response.json()
        if response.status_code != 200 or data.get('status') != 'ok' or any(
                data.get('checks', {}).get(key) != 'ok' for key in ('redis', 'disk', 'database')):
            raise MigrationError('Baseline health failed')


def wait_for_health(settings, attempts=30):
    for attempt in range(attempts):
        try:
            baseline_health(settings)
            return
        except (requests.RequestException, ValueError):
            if attempt + 1 == attempts:
                raise MigrationError('Health did not become ready after service start')
            time.sleep(1)


def rollback(state, record, settings):
    if not record['ownership_started'] and not record['created_configs']:
        command('systemctl', 'start', *UNITS)
        verify_identity(0, 0, False)
        wait_for_health(settings)
        record['status'] = 'ABORTED_BEFORE_ACCOUNT_CHANGE'
        save(state, record)
        cron.restore(Path(record['cron_state']))
        return
    command('systemctl', 'stop', UNITS[0])
    drain(record)
    command('systemctl', 'stop', *UNITS[1:])
    for path in DROPINS + [ENV]:
        if str(path) in record['created_configs'] and path.exists():
            expected = ENV_TEXT if path == ENV else DROPIN_TEXT
            if path.is_symlink() or path.read_text() != expected:
                raise MigrationError('Newer configuration edit prevents automatic rollback')
            path.unlink()
    if record['ownership_started']:
        command('setfacl', '--restore=' + str(state / 'data.acl'))
    command('systemctl', 'daemon-reload')
    command('systemctl', 'start', *UNITS)
    verify_identity(0, 0, False)
    recovery_settings = canary_settings(original_web_environment(), Path(settings['canary_fixture']))
    wait_for_health(recovery_settings)
    media_canary(recovery_settings)
    record['status'] = 'ROLLED_BACK_AND_CANARY_PASSED'
    save(state, record)
    cron.restore(Path(record['cron_state']))


def switch_account(state, record, user, settings):
    event('CLOSING_WEB_ADMISSION', note='Website may return 502/503 during drain and restart.')
    try:
        command('systemctl', 'stop', UNITS[0])
        drain(record)
        command('systemctl', 'stop', *UNITS[1:])
        if any(pid(unit) for unit in UNITS) or cron.cleanup_pids():
            raise MigrationError('Writers are still running')
        if cron.read_crontab() != (Path(record['cron_state']) / 'crontab.paused').read_text():
            raise MigrationError('Cleanup schedule changed during drain')
        entries = data_entries()
        (state / 'data.acl').write_text(command('getfacl', '-R', '-P', '-p', str(DATA)))
        record['ownership_started'] = True
        save(state, record)
        for path in entries:
            os.chown(path, user.pw_uid, user.pw_gid, follow_symlinks=False)
        cookie = HOME / 'cookies.txt'
        with SOURCE_COOKIE.open('rb') as source, cookie.open('xb') as target:
            shutil.copyfileobj(source, target)
        cookie.chmod(0o600)
        os.chown(cookie, user.pw_uid, user.pw_gid)
        SOURCE_COOKIE.chmod(0o600)
        for path in [ENV, *DROPINS]:
            record['created_configs'].append(str(path))
            save(state, record)
            write_new(path, ENV_TEXT if path == ENV else DROPIN_TEXT)
        command('systemctl', 'daemon-reload')
        command('systemd-analyze', 'verify', *UNITS)
        command('systemctl', 'start', *UNITS)
        event('SERVICES_STARTED_VALIDATING', note='Web is reachable; failures trigger rollback, not continued migration.')
        wait_for_health(settings)
        verify_identity(user.pw_uid, user.pw_gid, True)
        media_canary(settings)
        # Confirm both workers still have the intended identity after processing.
        verify_identity(user.pw_uid, user.pw_gid, True)
        record['status'] = 'MIGRATED_AND_CANARY_PASSED'
        save(state, record)
    except BaseException:
        event('ROLLBACK_STARTED', private_evidence_directory=str(state))
        try:
            rollback(state, record, settings)
            event(record['status'], private_evidence_directory=str(state))
        except BaseException:
            # Never resume an unverified web process following rollback failure.
            try:
                command('systemctl', 'stop', UNITS[0])
            except Exception:
                pass
            record['status'] = 'MANUAL_RECOVERY_REQUIRED'
            save(state, record)
            event('MANUAL_RECOVERY_REQUIRED', private_evidence_directory=str(state))
        raise
    try:
        cron.restore(Path(record['cron_state']))
        event('ACCOUNT_MIGRATION_VERIFIED', private_evidence_directory=str(state), cleanup_schedule='restored',
              resource_limits='unchanged', code_deployment=False)
    except Exception:
        event('ACCOUNT_MIGRATION_VERIFIED_CLEANUP_RESTORE_PENDING', private_evidence_directory=str(state),
              note='Services passed validation. Reconcile cron privately; do not overwrite newer edits.')


def validated_switch(state, record, user, settings):
    # Prove this exact authenticated API probe works before risking downtime.
    event('CHECKING_BASELINE_PROCESSING', private_evidence_directory=str(state))
    wait_for_health(settings)
    media_canary(settings)
    switch_account(state, record, user, settings)


def apply():
    user = pwd.getpwnam('vidapp')
    if user.pw_uid != 999 or user.pw_gid != 987 or user.pw_dir != str(HOME):
        raise MigrationError('Unexpected reviewed service account')
    for path in (HOME, CACHE):
        private(path, user.pw_uid)
    for binary in ('getfacl', 'setfacl', 'runuser', 'systemd-analyze'):
        if not shutil.which(binary):
            raise MigrationError('Missing preparation dependency')
    for path in [ENV, *DROPINS, HOME / 'cookies.txt']:
        if path.exists() or path.is_symlink():
            raise MigrationError('Migration target already exists; inspect prior attempt')
    source = SOURCE_COOKIE
    if source.is_symlink() or not source.is_file() or source.stat().st_uid != 0:
        raise MigrationError('Unexpected original cookie file')
    cron_state = active_cron_state()
    web_env = original_web_environment()
    if web_env.get('DOWNLOAD_DIR', str(DATA)) != str(DATA) or web_env.get('MEDIA_TOOLS_DIR', str(DATA / 'media_tools')) != str(DATA / 'media_tools'):
        raise MigrationError('Unexpected data layout')
    for unit in UNITS:
        info = properties(unit)
        if info.get('KillMode') != 'control-group':
            raise MigrationError('Nonstandard service KillMode needs review before stopping writers')
        if info.get('ActiveState') != 'active' or info.get('User', '') not in ('root', '', '0'):
            raise MigrationError('Unexpected baseline service')
        worker_env = environment_for(int(info['MainPID']))
        if worker_env.get('DOWNLOAD_DIR', str(DATA)) != str(DATA) or worker_env.get('MEDIA_TOOLS_DIR', str(DATA / 'media_tools')) != str(DATA / 'media_tools'):
            raise MigrationError('Unexpected worker data layout')
        if worker_env.get('YTDLP_COOKIES_FILE') != str(SOURCE_COOKIE):
            raise MigrationError('Unexpected original cookie configuration')
        if endpoint(worker_env) != endpoint(web_env):
            raise MigrationError('Web/worker queue mismatch')
        if any(Path(item).name >= DROPINS[0].name for item in info.get('DropInPaths', '').split()):
            raise MigrationError('Later drop-in requires private review')
    verify_identity(0, 0, False)
    state = Path(tempfile.mkdtemp(prefix='fastvideos-account-switch.', dir='/root'))
    for unit in UNITS:
        (state / (unit + '.before.txt')).write_text(command('systemctl', 'cat', unit))
    record = {'status': 'PREPARED', 'cron_state': str(cron_state), 'queue': endpoint(web_env),
              'created_configs': [], 'ownership_started': False}
    save(state, record)
    fixture = fixture_for(user, web_env.get('PATH', '/usr/local/bin:/usr/bin:/bin'))
    settings = canary_settings(web_env, fixture)
    record['fixture'] = str(fixture)
    save(state, record)
    event('PREPARATION_COMPLETE', private_evidence_directory=str(state), rollback_command=f'{os.sys.executable} -B {Path(__file__).resolve()} --rollback {state}')
    validated_switch(state, record, user, settings)


def manual_rollback(state):
    if (not state.is_absolute() or state.is_symlink() or state.resolve() != state
            or state.parent != Path('/root') or not state.name.startswith('fastvideos-account-switch.')):
        raise MigrationError('Use the original account-switch evidence directory')
    private(state)
    private(state / 'transaction.json')
    record = json.loads((state / 'transaction.json').read_text())
    if record.get('status') in ('ROLLED_BACK_AND_CANARY_PASSED', 'ABORTED_BEFORE_ACCOUNT_CHANGE'):
        raise MigrationError('Baseline already restored; no second rollback is needed')
    fixture = Path(record['fixture'])
    if fixture.is_symlink() or fixture.resolve().parent.parent != HOME or fixture.name != 'canary.mp4':
        raise MigrationError('Unexpected recovery canary fixture')
    if not record['ownership_started']:
        raise MigrationError('No account ownership change recorded; inspect existing result')
    private(state / 'data.acl')
    for path in DROPINS + [ENV]:
        if path.exists() and (path.is_symlink() or path.read_text() != (ENV_TEXT if path == ENV else DROPIN_TEXT)):
            raise MigrationError('Configuration changed after migration; review privately')
    # Re-pause only this cleanup job if its prior schedule has already been restored.
    current = cron.read_crontab()
    old = Path(record['cron_state'])
    private(old)
    if current != (old / 'crontab.paused').read_text():
        cron.paused_crontab(current)
        new_state = Path(tempfile.mkdtemp(prefix='fastvideos-cleanup-pause.', dir='/root'))
        cron.pause(new_state, current)
        record['cron_state'] = str(new_state)
        save(state, record)
    settings = {'canary_origin': 'http://127.0.0.1:8000', 'canary_fixture': str(fixture)}
    try:
        rollback(state, record, settings)
        event(record['status'], private_evidence_directory=str(state))
    except BaseException:
        try:
            command('systemctl', 'stop', UNITS[0])
        except Exception:
            pass
        record['status'] = 'MANUAL_RECOVERY_REQUIRED'
        save(state, record)
        raise


def interrupted(signum, frame):
    raise InterruptedError('Migration interrupted')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--apply', action='store_true')
    modes.add_argument('--rollback', type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if os.geteuid() != 0:
            raise MigrationError('Root operator required')
        signal.signal(signal.SIGTERM, interrupted)
        with Path('/root/.fastvideos-account-switch.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.apply:
                apply()
            else:
                manual_rollback(args.rollback)
    except BaseException as error:
        event('STOP_REVIEW_RESULT', error_type=type(error).__name__, reason=str(error) if isinstance(error, MigrationError) else 'Inspect the reported stage and private evidence', note='Do not blindly retry; preserve private evidence.')
        raise SystemExit(1)


if __name__ == '__main__':
    main()
