#!/usr/bin/env python3
"""Read-only account-migration inventory; never prints argv, secrets or file contents."""
import argparse
from collections import Counter
from importlib.metadata import distributions
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess

PROPERTIES = ('Id', 'LoadState', 'ActiveState', 'SubState', 'User', 'Group',
              'WorkingDirectory', 'FragmentPath', 'DropInPaths', 'MainPID',
              'Slice', 'ControlGroup', 'MemoryCurrent', 'MemoryHigh', 'MemoryMax',
              'CPUQuotaPerSecUSec', 'TasksCurrent', 'TasksMax', 'TimeoutStopUSec',
              'UMask', 'PrivateTmp', 'ProtectSystem', 'ProtectHome', 'NoNewPrivileges',
              'SupplementaryGroups', 'DynamicUser', 'RootDirectory', 'RootImage',
              'ReadWritePaths', 'ReadOnlyPaths')
PATH_KEYS = ('DOWNLOAD_DIR', 'MEDIA_TOOLS_DIR', 'STUDIO_DATA_DIR', 'HF_HOME',
             'XDG_CACHE_HOME', 'TMPDIR', 'HOME', 'YTDLP_COOKIES_FILE')
PACKAGES = {'flask', 'gunicorn', 'redis', 'rq', 'yt-dlp', 'gallery-dl', 'requests',
            'faster-whisper', 'ctranslate2', 'numpy', 'opencv-python-headless', 'torch'}


def selected_environment(raw):
    values = dict(part.split(b'=', 1) for part in raw.split(b'\0') if b'=' in part)
    result = {}
    for name in PATH_KEYS:
        raw_value = values.get(name.encode(), b'')
        value = raw_value.decode('utf-8', errors='replace')
        if value:
            result[name] = value if value.startswith('/') and not any(c in value for c in '\n\r\0') else '<non-absolute path; inspect privately>'
    return result


def metadata(path):
    p = Path(path)
    try:
        st = p.lstat()
        return {'path': str(p), 'uid': st.st_uid, 'gid': st.st_gid,
                'mode': oct(stat.S_IMODE(st.st_mode)), 'symlink': p.is_symlink(),
                'acl_present': any('posix_acl' in name for name in os.listxattr(p, follow_symlinks=False))}
    except OSError as error:
        return {'path': str(p), 'error': type(error).__name__}


def tree_summary(path, limit=50000):
    """Do not expose child filenames or traverse links/mounts. Bounded inspection."""
    root = Path(path)
    summary = {'entries': 0, 'symlinks': 0, 'other_mounts': 0, 'errors': 0,
               'truncated': False, 'owners': {}, 'group_or_other_writable': 0}
    if root.is_symlink() or not root.is_dir():
        summary['not_scanned'] = True
        return summary
    device = root.stat().st_dev
    owners = Counter()
    stack = [root]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    if summary['entries'] >= limit:
                        summary['truncated'] = True
                        summary['owners'] = dict(owners)
                        return summary
                    summary['entries'] += 1
                    try:
                        st = entry.stat(follow_symlinks=False)
                        if stat.S_ISLNK(st.st_mode):
                            summary['symlinks'] += 1
                            continue
                        if st.st_dev != device:
                            summary['other_mounts'] += 1
                            continue
                        owners[f'{st.st_uid}:{st.st_gid}'] += 1
                        summary['group_or_other_writable'] += bool(st.st_mode & 0o022)
                        if stat.S_ISDIR(st.st_mode):
                            stack.append(Path(entry.path))
                    except OSError:
                        summary['errors'] += 1
        except OSError:
            summary['errors'] += 1
    summary['owners'] = dict(owners)
    return summary


def unit_inventory(unit):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.@-]*\.service', unit):
        raise ValueError('Literal service name required')
    command = ['systemctl', 'show', unit]
    for key in PROPERTIES:
        command += ['-p', key]
    result = subprocess.run(command, capture_output=True, text=True, check=True, timeout=10)
    properties = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
    properties = {key: properties.get(key, '') for key in PROPERTIES}
    # ExecStart can embed credentials: parse only executable path, never return argv.
    result = subprocess.run(['systemctl', 'show', unit, '-p', 'ExecStart', '--value'],
                            capture_output=True, text=True, check=True, timeout=10)
    match = re.search(r'(?:\{|;)\s*path=([^;\s]+)', result.stdout)
    executable = match[1] if match and match[1].startswith('/') else None
    answer = {'properties': properties, 'configured_executable': executable}
    pid = int(properties.get('MainPID') or 0)
    if pid > 0:
        try:
            proc = Path('/proc') / str(pid)
            answer['process_identity'] = [line for line in (proc / 'status').read_text().splitlines()
                                          if line.startswith(('Uid:', 'Gid:', 'Groups:'))]
            answer['path_settings'] = selected_environment((proc / 'environ').read_bytes())
            answer['cgroup'] = (proc / 'cgroup').read_text().splitlines()
        except OSError as error:
            answer['process_error'] = type(error).__name__
    if executable:
        prefix = Path(executable).parent.parent
        versions = {}
        # Read distribution metadata only. Never execute/import production Python/code.
        for location in prefix.glob('lib/python*/site-packages'):
            for package in distributions(path=[str(location)]):
                name = package.metadata.get('Name', '').lower()
                if name in PACKAGES:
                    versions[name] = package.version
        answer['venv_dependencies'] = versions
    return answer


def collect(units, paths):
    report = {'schema': 1, 'read_only': True, 'services': {}, 'paths': {},
              'tools': {name: bool(shutil.which(name)) for name in
                        ('getfacl', 'setfacl', 'runuser', 'systemd-analyze')},
              'cpu_affinity_count': len(os.sched_getaffinity(0)),
              'host_memory_kib': int(next(line.split()[1] for line in
                  Path('/proc/meminfo').read_text().splitlines() if line.startswith('MemTotal:')))}
    try:
        user = pwd.getpwnam('vidapp')
        report['target_account'] = {'uid': user.pw_uid, 'gid': user.pw_gid, 'home': user.pw_dir, 'shell': user.pw_shell}
    except KeyError:
        report['target_account'] = None
    for name in units:
        try:
            report['services'][name] = unit_inventory(name)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            report['services'][name] = {'error': type(error).__name__}
    for name in paths:
        path = Path(name)
        if not path.is_absolute() or path == Path('/'):
            raise ValueError('Use explicit narrow absolute inventory paths')
        report['paths'][name] = {'metadata': metadata(path), 'tree': tree_summary(path),
                               'parents': [metadata(p) for p in path.parents]}
    report['root_cgroup_limits'] = {}
    for name in ('cpu.max', 'memory.max', 'memory.high', 'pids.max'):
        try:
            report['root_cgroup_limits'][name] = (Path('/sys/fs/cgroup') / name).read_text().strip()
        except OSError:
            report['root_cgroup_limits'][name] = 'unavailable'
    report['note'] = 'No FFmpeg/Nginx checks repeated. Paths are metadata only; review before sharing. Quotas and custom paths still need operator confirmation.'
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--unit', action='append', required=True)
    parser.add_argument('--path', action='append', required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(collect(args.unit, args.path), indent=2))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(json.dumps({'error': type(error).__name__, 'read_only': True}))
        raise SystemExit(1)
