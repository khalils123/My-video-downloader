#!/usr/bin/env python3
"""Record the owner's explicit public-access decision using saved evidence only."""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

from install_prepared_gate import protected
from prepare_maintenance_phases import write_future_commands

BLOCKER = 'authentication policy decision (guard currently disabled)'


def review_public_policy(report):
    if (report.get('status') != 'PREPARATION_COMPLETE_AUTH_REVIEW_REQUIRED'
            or report.get('live_changes') is not False
            or report.get('authentication', {}).get('status') != 'NOT_ENFORCED_REQUIRES_POLICY_REVIEW'
            or BLOCKER not in report.get('blocked', [])):
        raise ValueError('Expected completed preparation with only authentication policy awaiting decision')
    updated = deepcopy(report)
    updated['status'] = 'PREPARATION_COMPLETE_REVIEW_REQUIRED'
    updated['visitor_access_policy'] = 'public'
    updated['authentication']['status'] = 'PUBLIC_ACCESS_EXPLICITLY_SELECTED'
    updated['authentication']['guard_enabled'] = False
    updated['authentication']['authentication_verified'] = False
    updated['blocked'] = [item for item in report['blocked'] if item != BLOCKER]
    updated['evidence_reused_without_rerunning_checks'] = True
    updated['live_action_authorized'] = False
    return updated


def record(source):
    if os.geteuid() != 0:
        raise ValueError('Root required')
    os.umask(0o077)
    if source.parent != Path('/root') or not source.name.startswith('fastvideos-maintenance-plan-'):
        raise ValueError('Expected original root-private preparation directory')
    protected(source)
    metadata = source.stat()
    if stat.S_IMODE(metadata.st_mode) != 0o700:
        raise ValueError('Preparation directory must be private')
    saved = {}
    for entry in source.iterdir():
        protected(entry)
        if not entry.is_file() or entry.stat().st_mode & 0o077:
            raise ValueError('Private regular evidence files required')
        saved[entry.name] = entry.read_bytes()
    report = review_public_policy(json.loads(saved['summary.json']))
    for name, key in [('nginx-site.original', 'original_sha256'), ('nginx-site.candidate', 'candidate_sha256')]:
        if hashlib.sha256(saved[name]).hexdigest() != report['nginx'][key]:
            raise ValueError('Saved Nginx evidence changed')
    # Retain the original unchanged. No systemctl, HTTP, Redis, config or gate writes.
    target = Path(tempfile.mkdtemp(prefix='fastvideos-maintenance-plan-', dir='/root'))
    for name, content in saved.items():
        (target / name).write_bytes(content)
    report['policy_source_directory'] = str(source)
    report['policy_source_summary_sha256'] = hashlib.sha256(saved['summary.json']).hexdigest()
    report['future_commands'] = str(target / 'future-commands.txt')
    write_future_commands(target)
    # Publish the new review status last; incomplete copies keep the old blocker.
    (target / 'summary.json').write_text(json.dumps(report, indent=2))
    print(json.dumps({'status': 'PUBLIC_ACCESS_POLICY_RECORDED', 'private_preparation_directory': str(target),
        'visitor_access_policy': 'public', 'existing_report_preserved': str(source),
        'live_changes': False, 'live_action_authorized': False, 'remaining_blockers': report['blocked']}, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--visitor-policy', choices=['public'], required=True)
    args = parser.parse_args()
    try:
        record(args.state)
    except Exception as error:
        print('Public policy recording refused: ' + type(error).__name__)
        raise SystemExit(1)
