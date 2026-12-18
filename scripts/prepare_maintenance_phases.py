#!/usr/bin/env python3
"""Prepare private maintenance artifacts. No apply, drain, reload or restart mode."""
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import shlex
import stat
import subprocess
import tempfile
import uuid

import requests

CONFIG = Path('/etc/fastvideos/release-hooks.json')
SITE = Path('/etc/nginx/sites-enabled/vidapp')
UNITS = ('vidapp.service', 'vidapp-worker@1.service', 'vidapp-worker@2.service')
HOSTS = {'fastvideosdownloader.com', 'www.fastvideosdownloader.com'}
STAGE = 'initial checks'


def run(argv):
    return subprocess.run(argv, capture_output=True, check=True, timeout=30).stdout.decode()


def private_config():
    metadata = CONFIG.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0 or stat.S_IMODE(metadata.st_mode) != 0o600:
        raise ValueError('Protected configuration required')
    return json.loads(CONFIG.read_bytes())


def tokens(source):
    """Nginx structural lexer; preserve character offsets, reject broken syntax."""
    pattern = re.compile(r'\s+|\#[^\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{};]|(?:\\.|[^\s{};#\'"\\])+')
    result = []
    offset = 0
    while offset < len(source):
        match = pattern.match(source, offset)
        if not match:
            raise ValueError('Unsupported Nginx syntax')
        value = match.group()
        if not value.isspace() and not value.startswith('#'):
            result.append((value, offset, match.end()))
        offset = match.end()
    return result


def gate_candidate(source, gate):
    if gate != '/var/lib/fastvideos-release/maintenance':
        raise ValueError('Custom gate requires private review')
    if 'FASTVIDEOS_PREPARED_GATE' in source or gate in source:
        raise ValueError('Gate already present; inspect existing installation')
    ts = tokens(source)
    stack, blocks, statement = [], [], []
    for index, (value, start, end) in enumerate(ts):
        if value == '{':
            stack.append((list(statement), index)); statement = []
        elif value == '}':
            if not stack:
                raise ValueError('Unbalanced Nginx block')
            header, opening = stack.pop()
            if header == ['server']:
                blocks.append((opening, index))
            statement = []
        elif value == ';':
            statement = []
        else:
            statement.append(value)
    if stack:
        raise ValueError('Unbalanced Nginx block')
    insertions = []
    for opening, closing in blocks:
        depth, row, directives = 0, [], []
        for value, _, _ in ts[opening + 1:closing]:
            if value == '{':
                depth += 1; row = []
            elif value == '}':
                depth -= 1; row = []
            elif depth == 0 and value == ';':
                directives.append(row); row = []
            elif depth == 0:
                row.append(value.strip('\"\''))
        names = {name for row in directives if row and row[0] == 'server_name' for name in row[1:]}
        tls = any(row and row[0] == 'listen' and 'ssl' in row and any('443' == x.split(':')[-1] for x in row[1:]) for row in directives)
        if names & HOSTS and tls:
            if not names <= HOSTS:
                raise ValueError('Shared HTTPS server block requires review')
            if any(row and row[0] in ('include', 'open_file_cache', 'if') for row in directives):
                raise ValueError('Server includes/cache directives require manual gate review')
            insertions.append(ts[opening][2])
    if len(insertions) != 1:
        raise ValueError('Expected one canonical HTTPS server block')
    snippet = '\n    # FASTVIDEOS_PREPARED_GATE (inactive until separately authorized)\n    open_file_cache off;\n    if (-f ' + gate + ') { return 503; }\n'
    pos = insertions[0]
    return source[:pos] + snippet + source[pos:]


def authentication_policy(environments):
    """Classify observed process flags; never treat an unused password as a guard."""
    modes = []
    for env in environments:
        user = bool(env.get(b'SITE_USER', b'').strip())
        password = bool(env.get(b'SITE_PASSWORD', b'').strip())
        if user != password:
            raise ValueError('Partially configured site authentication')
        modes.append('enforced' if user or env.get(b'MEDIA_TOOLS_REQUIRE_AUTH') == b'1' else 'disabled')
    if not modes or len(set(modes)) != 1:
        raise ValueError('Web processes disagree on authentication policy')
    return modes[0]


def running_authentication_policy():
    pid = int(run(['systemctl', 'show', 'vidapp.service', '-p', 'MainPID', '--value']).strip())
    if pid <= 0:
        raise ValueError('Web service inactive')
    children = [int(x) for x in Path(f'/proc/{pid}/task/{pid}/children').read_text().split()]
    if not children:
        raise ValueError('No running web publishers')
    environments = []
    for process in [pid, *children]:
        raw = Path(f'/proc/{process}/environ').read_bytes()
        environments.append(dict(entry.split(b'=', 1) for entry in raw.split(b'\0') if b'=' in entry))
    return authentication_policy(environments)


def auth_check(settings, origin):
    # GET-only status lookup using a random nonexistent task; no upload/enqueue.
    auth = settings.get('canary_auth')
    if not isinstance(auth, list) or len(auth) != 2 or not all(isinstance(x, str) and x for x in auth):
        raise ValueError('Private canary credentials required')
    if origin not in ('http://127.0.0.1:8000', 'https://fastvideosdownloader.com'):
        raise ValueError('Unapproved authentication origin')
    path = '/tools/api/status/' + uuid.uuid4().hex
    statuses = []
    with requests.Session() as session:
        session.trust_env = False
        for credentials in (None, ('invalid-check', uuid.uuid4().hex), tuple(auth)):
            response = session.get(origin + path, auth=credentials, timeout=(3, 10), allow_redirects=False)
            statuses.append(response.status_code)
            response.close()
    if statuses != [401, 401, 404]:
        raise ValueError('Authentication contract differs; inspect privately')
    return {'anonymous': 401, 'invalid_credentials': 401, 'configured_credentials_missing_task': 404}


def publisher_inventory(state):
    # Never print cron text, argv, unit definitions, or environment values.
    roots = ['/etc/crontab', '/etc/cron.d', '/var/spool/cron/crontabs',
             '/etc/cron.hourly', '/etc/cron.daily', '/etc/cron.weekly', '/etc/cron.monthly']
    matches = []
    pattern = re.compile(rb'/opt/vidapp|vidcapture|video-downloader|\brq\b|fastvideos|\bredis\b', re.I)
    for name in roots:
        root = Path(name)
        paths = sorted(root.iterdir()) if root.is_dir() else [root]
        for path in paths:
            if path.is_file():
                lines = path.read_bytes().splitlines()
                numbers = [i for i, line in enumerate(lines, 1) if line.strip() and not line.lstrip().startswith(b'#') and pattern.search(line)]
                if numbers:
                    matches.append({'path': str(path), 'lines': numbers})
    # Includes inactive definitions, so enabled future/timer publishers are visible.
    unit_lines = run(['systemctl', 'list-unit-files', '--type=service', '--no-legend', '--no-pager']).splitlines()
    units, unreadable_units = [], []
    for row in unit_lines:
        fields = row.split()
        if not fields or not re.fullmatch(r'[A-Za-z0-9_.@\\:-]+\.service', fields[0]):
            continue
        name = fields[0]
        try:
            definition = run(['systemctl', 'cat', name])
        except subprocess.CalledProcessError:
            unreadable_units.append(name)
            continue
        actionable = '\n'.join(line for line in definition.splitlines() if line.strip() and not line.lstrip().startswith(('#', ';')))
        if pattern.search(actionable.encode()):
            units.append(name)
            (state / ('unit-' + str(len(units)) + '.txt')).write_text(definition)
    timers = run(['systemctl', 'list-timers', '--all', '--no-pager', '--no-legend'])
    (state / 'timers.private.txt').write_text(timers)
    pids = []
    for path in Path('/proc').iterdir():
        if path.name.isdecimal() and int(path.name) != os.getpid():
            try:
                if pattern.search((path / 'cmdline').read_bytes()):
                    pids.append(int(path.name))
            except (FileNotFoundError, ProcessLookupError):
                pass
    result = {'cron_candidates': matches, 'service_candidates': units, 'unreadable_units': unreadable_units, 'process_candidates': sorted(pids),
              'completeness': 'REQUIRES_OPERATOR_REVIEW: indirect scripts, containers, remote publishers and schedulers may not match'}
    (state / 'publisher-inventory.json').write_text(json.dumps(result, indent=2))
    return result


def service_properties(unit):
    names = ['Id', 'ActiveState', 'User', 'Slice', 'ControlGroup', 'MemoryCurrent', 'MemoryPeak',
             'MemoryHigh', 'MemoryMax', 'TasksCurrent', 'TasksMax', 'CPUQuotaPerSecUSec', 'MainPID']
    argv = ['systemctl', 'show', unit]
    for name in names:
        argv.extend(['-p', name])
    return dict(line.split('=', 1) for line in run(argv).splitlines() if '=' in line)


def resource_inventory():
    services = {unit: service_properties(unit) for unit in UNITS}
    worker_slice = services[UNITS[1]].get('Slice')
    if not worker_slice or worker_slice != services[UNITS[2]].get('Slice') or worker_slice == services[UNITS[0]].get('Slice'):
        raise ValueError('Workers must share an isolated existing slice')
    slice_properties = service_properties(worker_slice)
    relative = slice_properties.get('ControlGroup', '')
    if not relative.startswith('/') or '..' in Path(relative).parts:
        raise ValueError('Invalid cgroup path')
    root = Path('/sys/fs/cgroup')
    group = root / relative.lstrip('/')
    ancestors = {}
    cursor = group
    while True:
        values = {}
        for name in ('cpu.max', 'cpuset.cpus.effective', 'memory.current', 'memory.peak', 'memory.high', 'memory.max', 'memory.events', 'pids.current', 'pids.max'):
            path = cursor / name
            values[name] = path.read_text().strip() if path.is_file() else 'unavailable'
        ancestors[str(cursor)] = values
        if cursor == root:
            break
        cursor = cursor.parent
    members = sorted(str(path.parent.relative_to(group)) for path in group.rglob('cgroup.procs') if path.read_text().strip())
    meminfo = dict((line.split(':')[0], line.split(':')[1].strip()) for line in Path('/proc/meminfo').read_text().splitlines() if line.startswith(('MemTotal:', 'MemAvailable:', 'SwapTotal:', 'SwapFree:')))
    return {'services': services, 'shared_slice': worker_slice, 'slice': slice_properties,
            'ancestors': ancestors, 'populated_cgroups': members, 'memory': meminfo,
            'cpu_affinity_count': len(os.sched_getaffinity(0)),
            'proposal': {'shared_CPUQuota': '300%', 'per_worker_CPUQuota': 'unchanged',
                         'MemoryHigh': 'unchanged pending representative peak measurements',
                         'MemoryMax': 'unchanged pending representative peak measurements',
                         'TasksMax': 'unchanged pending peak thread/process measurements',
                         'status': 'NOT_APPLIED; ancestor capacity and slice membership require review'}}


def write_future_commands(state):
    kit = Path(__file__).resolve().parent
    python = '/opt/fastvideos/control/.venv/bin/python'
    def command(script, action):
        return ' '.join(shlex.quote(str(value)) for value in (python, kit / script, action, state))
    future = [
        '# FUTURE PHASES ONLY: separate authorization required; review summary first.',
        '# Install inactive gate (reloads Nginx; does not activate maintenance):',
        command('install_prepared_gate.py', '--apply'),
        '# Roll back inactive gate installation (reloads Nginx):',
        command('install_prepared_gate.py', '--rollback'),
        '# Runtime CPU pilot after capacity review:',
        command('apply_worker_cpu_pilot.py', '--apply'),
        '# Roll back runtime CPU pilot:',
        command('apply_worker_cpu_pilot.py', '--rollback'),
        '# Drain observation ONLY after separate gate activation/publisher-pause authorization:',
        ' '.join(shlex.quote(str(value)) for value in (python, kit / 'observe_legacy_drain.py', '--observe-authorized-drain')),
    ]
    (state / 'future-commands.txt').write_text('\n'.join(future) + '\n')


def prepare():
    global STAGE
    if os.geteuid() != 0:
        raise ValueError('Run as root')
    os.umask(0o077)
    settings = private_config()
    gate = Path(settings['gate'])
    if gate != Path('/var/lib/fastvideos-release/maintenance') or os.path.lexists(gate):
        raise ValueError('Canonical gate must be absent')
    state = Path(tempfile.mkdtemp(prefix='fastvideos-maintenance-plan-', dir='/root'))
    print(json.dumps({'private_preparation_directory': str(state)}), flush=True)
    report = {'status': 'PREPARING', 'live_changes': False}
    try:
        STAGE = 'effective authentication policy'
        auth_policy = running_authentication_policy()
        if auth_policy == 'disabled':
            report['authentication'] = {
                'status': 'NOT_ENFORCED_REQUIRES_POLICY_REVIEW',
                'reason': 'Media guard disabled and site-wide credentials unconfigured in all web processes',
                'http_probes': 'SKIPPED: prior 404 observations cannot validate an inactive guard',
                'policy_changed': False,
            }
        else:
            STAGE = 'authentication verification (GET only)'
            report['authentication'] = {origin: auth_check(settings, origin) for origin in
                                        ('http://127.0.0.1:8000', 'https://fastvideosdownloader.com')}
        STAGE = 'publisher inventory'
        report['publishers'] = publisher_inventory(state)
        STAGE = 'worker resource inventory'
        report['resources'] = resource_inventory()
        STAGE = 'inactive Nginx gate candidate'
        actual = SITE.resolve(strict=True)
        for path in (actual, *actual.parents):
            metadata = path.stat()
            if metadata.st_uid != 0 or metadata.st_mode & 0o022:
                raise ValueError('Nginx target must be root-protected')
        original = actual.read_text()
        candidate = gate_candidate(original, str(gate))
        (state / 'nginx-site.original').write_text(original)
        (state / 'nginx-site.candidate').write_text(candidate)
        report['nginx'] = {'enabled_path': str(SITE), 'resolved_target': str(actual),
                           'original_sha256': hashlib.sha256(original.encode()).hexdigest(),
                           'candidate_sha256': hashlib.sha256(candidate.encode()).hexdigest(),
                           'validation': 'STRUCTURAL_ONLY: full nginx -t required before any authorized reload',
                           'gate_present': False}
        (state / 'worker-cpu-proposal.conf').write_text('[Slice]\nCPUAccounting=yes\nCPUQuota=300%\n')
        write_future_commands(state)
        report['future_commands'] = str(state / 'future-commands.txt')
        report['status'] = ('PREPARATION_COMPLETE_AUTH_REVIEW_REQUIRED' if auth_policy == 'disabled'
                            else 'PREPARATION_COMPLETE_REVIEW_REQUIRED')
        report['blocked'] = (['authentication policy decision (guard currently disabled)'] if auth_policy == 'disabled' else []) + ['publisher completeness and pause plan', 'full candidate Nginx validation',
                             'maintenance activation and verified ingress closure', 'stable queue drain',
                             'resource pilot approval and peak-memory measurements']
    except Exception:
        report['status'] = 'PREPARATION_FAILED_NO_LIVE_CHANGES'
        report['failed_stage'] = STAGE
        raise
    finally:
        (state / 'summary.json').write_text(json.dumps(report, indent=2))
        # Output only sanitized metadata. Private candidates/definitions retained.
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    try:
        import sys
        if len(sys.argv) != 1:
            raise ValueError('Preparation only; no activation mode')
        prepare()
    except Exception as error:
        print('Maintenance preparation refused at ' + STAGE + ': ' + type(error).__name__)
        raise SystemExit(1)
