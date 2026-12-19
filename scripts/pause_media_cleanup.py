#!/usr/bin/env python3
"""Pause/restore only the reviewed media-cleanup cron entry; never restart services."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile

TARGET = '/opt/vidapp/cleanup_media_tools.py'
MARKER = '# FASTVIDEOS_ACCOUNT_MIGRATION_PAUSED '


def paused_crontab(original):
    lines = original.splitlines(keepends=True)
    indexes = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        fields = stripped.split(None, 1 if stripped.startswith('@') else 5)
        if len(fields) != (2 if stripped.startswith('@') else 6):
            continue
        if stripped.startswith('@'):
            valid_schedule = fields[0] in ('@reboot', '@yearly', '@annually', '@monthly', '@weekly', '@daily', '@midnight', '@hourly')
        else:
            valid_schedule = all(re.fullmatch(r'[A-Za-z0-9*/,\-]+', part) for part in fields[:5])
        if not valid_schedule:
            continue
        args = shlex.split(fields[-1])
        if TARGET in args:
            # Refuse compound jobs: pausing those could also suppress unrelated work.
            lexer = shlex.shlex(fields[-1], posix=True, punctuation_chars=';&|<>')
            lexer.whitespace_split = True
            if any(token in (';', '&&', '||', '|', '&') for token in lexer):
                raise ValueError('Compound cron job requires private review')
            indexes.append(index)
    if len(indexes) != 1 or any(MARKER in line for line in lines):
        raise ValueError('Expected exactly one active target and no prior pause marker')
    lines[indexes[0]] = MARKER + lines[indexes[0]]
    return ''.join(lines)


def read_crontab():
    return subprocess.run(['crontab', '-l'], capture_output=True, text=True,
                          check=True, timeout=10).stdout


def install_crontab(content):
    subprocess.run(['crontab', '-'], input=content, capture_output=True, text=True,
                   check=True, timeout=10)


def cleanup_pids():
    # Read cmdlines privately; print only PID numbers, never command arguments.
    found = []
    for entry in Path('/proc').iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            argv = (entry / 'cmdline').read_bytes().split(b'\0')
            if TARGET.encode() in argv:
                found.append(int(entry.name))
        except (FileNotFoundError, ProcessLookupError):
            continue
    return sorted(found)


def pause(directory, original):
    after = paused_crontab(original)
    for name, content in (('crontab.before', original), ('crontab.paused', after)):
        with (directory / name).open('x') as stream:
            stream.write(content)
        (directory / name).chmod(0o600)
    if read_crontab() != original:
        raise ValueError('Crontab changed concurrently; no installation attempted')
    install_crontab(after)
    if read_crontab() != after:
        raise ValueError('Installed crontab differs; preserve evidence and stop')
    return cleanup_pids()


def restore(directory):
    if (not directory.is_absolute() or directory.is_symlink() or directory.resolve() != directory
            or directory.parent != Path('/root') or not directory.name.startswith('fastvideos-cleanup-pause.')
            or directory.stat().st_uid != 0 or directory.stat().st_mode & 0o077):
        raise ValueError('Use the original private root-owned pause directory')
    contents = {}
    for name in ('crontab.before', 'crontab.paused'):
        path = directory / name
        if path.is_symlink() or path.stat().st_uid != 0 or path.stat().st_mode & 0o077:
            raise ValueError('Untrusted saved crontab')
        contents[name] = path.read_text()
    return restore_contents(contents['crontab.before'], contents['crontab.paused'])


def restore_contents(before, after):
    if paused_crontab(before) != after:
        raise ValueError('Saved pair does not match the scoped transformation')
    current = read_crontab()
    if current == before:
        return 'ALREADY_RESTORED'
    if current != after:
        raise ValueError('Crontab changed since pause; reconcile without overwriting newer edits')
    install_crontab(before)
    if read_crontab() != before:
        raise ValueError('Restore verification failed')
    return 'CLEANUP_SCHEDULE_RESTORED'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('pause', 'restore'))
    parser.add_argument('directory', type=Path, nargs='?')
    args = parser.parse_args()
    os.umask(0o077)
    state = None
    try:
        if os.geteuid() != 0:
            raise ValueError('Root crontab operation requires root')
        if args.action == 'pause':
            if args.directory:
                raise ValueError('Pause always creates a fresh private directory')
            original = read_crontab()
            paused_crontab(original)  # Validate scope before creating the evidence directory.
            state = Path(tempfile.mkdtemp(prefix='fastvideos-cleanup-pause.', dir='/root'))
            running = pause(state, original)
            print(json.dumps({'status': 'CLEANUP_SCHEDULE_PAUSED', 'state_directory': str(state),
                              'running_cleanup_pids': running, 'services_restarted': False,
                              'restore_command': f'/usr/bin/python3 {Path(__file__).resolve()} restore {state}',
                              'next': 'Wait for listed cleanup PIDs to finish; do not kill them. Keep cron backups private.'}, indent=2))
        else:
            if not args.directory:
                raise ValueError('Specify the saved pause directory')
            state = args.directory
            print(json.dumps({'status': restore(state), 'services_restarted': False}))
    except Exception as error:
        print(json.dumps({'status': 'STOP_REVIEW_REQUIRED', 'error_type': type(error).__name__,
                          'private_state_directory': str(state) if state else None,
                          'note': 'If a state directory exists, cron may already be paused. Inspect privately; do not blindly retry.'}))
        raise SystemExit(1)


if __name__ == '__main__':
    main()
