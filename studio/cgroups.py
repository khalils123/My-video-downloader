"""Read effective cgroup-v2 constraints for the current process and its ancestors."""
import re
from pathlib import Path, PurePosixPath


def _unescape(value):
    return re.sub(r'\\([0-7]{3})', lambda match: chr(int(match[1], 8)), value)


def directories(cgroup_text=None, mountinfo_text=None):
    """Handle systemd slices, delegated mounts and container cgroup namespaces."""
    try:
        if cgroup_text is None:
            cgroup_text = Path('/proc/self/cgroup').read_text()
        if mountinfo_text is None:
            mountinfo_text = Path('/proc/self/mountinfo').read_text()
        group = next(line[3:] for line in cgroup_text.splitlines() if line.startswith('0::'))
        group_path = PurePosixPath(group)
        if not group_path.is_absolute() or '..' in group_path.parts:
            return []
        for line in mountinfo_text.splitlines():
            fields = line.split()
            separator = fields.index('-')
            if fields[separator + 1] != 'cgroup2':
                continue
            mount_root = PurePosixPath(_unescape(fields[3]))
            mount = Path(_unescape(fields[4]))
            if group_path.is_relative_to(mount_root):
                relative = group_path.relative_to(mount_root)
            elif group_path == PurePosixPath('/'):
                relative = PurePosixPath('.')  # Namespaced process sees mount root as /.
            else:
                continue
            current = mount / relative
            if not current.is_dir():
                continue
            result = []
            while True:
                result.append(current)
                if current == mount:
                    return result
                current = current.parent
    except (OSError, ValueError, StopIteration, IndexError):
        pass
    return []


def limits(cpus, total, available, paths=None):
    capacity = float(cpus)
    for directory in directories() if paths is None else paths:
        try:
            quota, period = (directory / 'cpu.max').read_text().split()
            if quota != 'max' and int(quota) > 0 and int(period) > 0:
                capacity = min(capacity, int(quota) / int(period))
        except (OSError, ValueError):
            pass
        try:
            entries = (directory / 'cpuset.cpus.effective').read_text().strip().split(',')
            count = 0
            for entry in entries:
                bounds = entry.split('-')
                first, last = int(bounds[0]), int(bounds[-1])
                if first < 0 or last < first or len(bounds) > 2:
                    raise ValueError('Invalid cpuset')
                count += last - first + 1
            if count:
                capacity = min(capacity, count)
        except (OSError, ValueError):
            pass
        try:
            maximum = int((directory / 'memory.max').read_text())
            if maximum > 0:
                total = min(total, maximum)
                # Even if memory.current is unavailable, do not use host-scale
                # availability inside a small capped service.
                available = min(available, maximum)
                try:
                    used = int((directory / 'memory.current').read_text())
                    available = min(available, max(0, maximum - used))
                except (OSError, ValueError):
                    pass
        except (OSError, ValueError):
            pass
    return capacity, total, available
