#!/usr/bin/env python3
"""Print a conservative two-worker systemd budget; never installs or restarts anything."""
import argparse
import json
import os
from pathlib import Path


def budget(cpus, ram_mib):
    if cpus < 2 or ram_mib < 6144:
        raise ValueError('Two-worker pilot needs at least 2 CPUs and 6 GiB; plan a serialized workload separately')
    # Reserve at least half RAM for OS, web, Redis, cache, backup and safety margin.
    memory_max = min(4096, ram_mib // 2)
    return {'cpu_quota_percent': min(150, (cpus - 1) * 100),
            'memory_high_mib': memory_max * 3 // 4, 'memory_max_mib': memory_max,
            'tasks_max': 256, 'workers': 2, 'threads_per_worker': 1}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cpus', type=int, default=len(os.sched_getaffinity(0)))
    parser.add_argument('--ram-mib', type=int, default=int(next(
        line.split()[1] for line in Path('/proc/meminfo').read_text().splitlines()
        if line.startswith('MemTotal:'))) // 1024)
    parser.add_argument('--format', choices=['json', 'slice'], default='json')
    args = parser.parse_args()
    try:
        b = budget(args.cpus, args.ram_mib)
    except ValueError as error:
        parser.error(str(error))
    if args.format == 'json':
        print(json.dumps(b, indent=2))
    else:
        print('[Unit]\nDescription=FastVideos shared two-worker pilot budget\n\n[Slice]')
        print('CPUAccounting=yes\nMemoryAccounting=yes\nTasksAccounting=yes')
        print(f'CPUQuota={b["cpu_quota_percent"]}%\nMemoryHigh={b["memory_high_mib"]}M\nMemoryMax={b["memory_max_mib"]}M\nTasksMax={b["tasks_max"]}')


if __name__ == '__main__':
    main()
