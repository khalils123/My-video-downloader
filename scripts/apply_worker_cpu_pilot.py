#!/usr/bin/env python3
"""Future authorized runtime-only shared CPU pilot; no worker restarts."""
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys

from prepare_maintenance_phases import UNITS, resource_inventory, private_config
from install_prepared_gate import protected, health, maintenance_lock


def cpu_quota(value):
    quota, period = value.split()
    return 'infinity' if quota == 'max' else str(Decimal(quota) * 100 / Decimal(period)) + '%'


def validate_capacity(inventory):
    if inventory['cpu_affinity_count'] < 4:
        raise ValueError('Four effective CPUs required for this pilot')
    group = '/sys/fs/cgroup' + inventory['slice']['ControlGroup']
    for path, values in inventory['ancestors'].items():
        raw = values['cpu.max']
        if raw != 'unavailable':
            quota, period = raw.split()
            floor = 3 if path == group else 4
            if quota != 'max' and Decimal(quota) / Decimal(period) < floor:
                raise ValueError('Existing CPU constraint must not be relaxed or exhausted')
        cpus = values['cpuset.cpus.effective']
        if cpus != 'unavailable':
            count = 0
            for item in cpus.split(','):
                limits = item.split('-')
                count += int(limits[-1]) - int(limits[0]) + 1
            if count < 4:
                raise ValueError('Ancestor cpuset has fewer than four CPUs')
    for member in inventory['populated_cgroups']:
        if member.split('/')[0] not in UNITS[1:]:
            raise ValueError('Shared slice includes another workload')
    for unit in UNITS:
        row = inventory['services'][unit]
        if row['User'] != 'vidapp' or row['ActiveState'] != 'active':
            raise ValueError('Preserve both active workers and dedicated account')
    return group


def set_quota(unit, quota):
    subprocess.run(['systemctl', 'set-property', '--runtime', unit, 'CPUQuota=' + quota],
                   capture_output=True, check=True, timeout=30)


def apply(state):
    if os.geteuid() != 0:
        raise ValueError('Root required')
    os.umask(0o077)
    protected(state); protected(state / 'summary.json')
    reviewed = json.loads((state / 'summary.json').read_bytes())
    if reviewed['status'] != 'PREPARATION_COMPLETE_REVIEW_REQUIRED':
        raise ValueError('Incomplete preparation')
    inventory = resource_inventory()
    group = validate_capacity(inventory)
    unit = inventory['shared_slice']
    if unit != reviewed['resources']['shared_slice']:
        raise ValueError('Worker slice changed since preparation')
    old = (Path(group) / 'cpu.max').read_text().strip()
    if old != reviewed['resources']['ancestors'][group]['cpu.max']:
        raise ValueError('CPU limit changed since preparation')
    settings = private_config()
    health(settings)
    evidence = state / 'cpu-pilot-before.json'
    with evidence.open('x') as stream:
        json.dump({'slice': unit, 'cpu_max': old, 'quota': cpu_quota(old)}, stream)
    try:
        set_quota(unit, '300%')
        quota, period = (Path(group) / 'cpu.max').read_text().split()
        if quota == 'max' or Decimal(quota) / Decimal(period) != 3:
            raise ValueError('Effective shared quota was not applied')
        health(settings)
        print('CPU_PILOT_APPLIED_RUNTIME_ONLY; shared 300%; memory/process limits unchanged')
    except Exception:
        set_quota(unit, cpu_quota(old))
        restored = (Path(group) / 'cpu.max').read_text().strip()
        if cpu_quota(restored) != cpu_quota(old):
            raise RuntimeError('CPU_ROLLBACK_FAILED') from None
        print('CPU_AUTOMATIC_ROLLBACK_COMPLETED')
        raise


def rollback(state):
    if os.geteuid() != 0:
        raise ValueError('Root required')
    protected(state); protected(state / 'cpu-pilot-before.json')
    evidence = json.loads((state / 'cpu-pilot-before.json').read_bytes())
    inventory = resource_inventory()
    if inventory['shared_slice'] != evidence['slice']:
        raise ValueError('Worker slice changed')
    group = Path('/sys/fs/cgroup') / inventory['slice']['ControlGroup'].lstrip('/')
    if cpu_quota((group / 'cpu.max').read_text().strip()) != '300%':
        raise ValueError('Current quota changed; do not overwrite later administrator edits')
    set_quota(evidence['slice'], evidence['quota'])
    if cpu_quota((group / 'cpu.max').read_text().strip()) != evidence['quota']:
        raise RuntimeError('CPU_ROLLBACK_FAILED')
    print('CPU_PILOT_ROLLED_BACK; original effective quota restored; evidence retained')


if __name__ == '__main__':
    try:
        if len(sys.argv) != 3 or sys.argv[1] not in ('--apply', '--rollback'):
            raise ValueError('Separate authorization and --apply STATE required')
        with maintenance_lock():
            if sys.argv[1] == '--rollback':
                rollback(Path(sys.argv[2]))
            else:
                apply(Path(sys.argv[2]))
    except Exception as error:
        print('CPU pilot refused/failed: ' + type(error).__name__)
        raise SystemExit(1)
