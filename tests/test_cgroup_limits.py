from studio.cgroups import directories, limits


def group(path, cpu='max 100000', memory='max', current='0', cpuset='0-3'):
    path.mkdir(parents=True, exist_ok=True)
    for name, value in [('cpu.max', cpu), ('memory.max', memory), ('memory.current', current), ('cpuset.cpus.effective', cpuset)]:
        (path / name).write_text(value)
    return path


def test_systemd_worker_reads_parent_slice_and_root(tmp_path):
    child = group(tmp_path / 'system.slice/workers.slice/worker.service')
    mountinfo = f'42 21 0:30 / {tmp_path} rw - cgroup2 cgroup rw\n'
    paths = directories('0::/system.slice/workers.slice/worker.service\n', mountinfo)
    assert paths == [child, child.parent, child.parent.parent, tmp_path]


def test_delegated_mount_and_namespace_root(tmp_path):
    group(tmp_path / 'worker.service')
    mountinfo = f'42 21 0:30 /system.slice/workers.slice {tmp_path} rw - cgroup2 cgroup rw\n'
    assert directories('0::/system.slice/workers.slice/worker.service', mountinfo) == [tmp_path / 'worker.service', tmp_path]
    assert directories('0::/', mountinfo) == [tmp_path]


def test_reject_path_outside_mount(tmp_path):
    assert directories('0::/../../escape', f'42 21 0:30 / {tmp_path} rw - cgroup2 cgroup rw') == []


def test_parent_cpu_and_shared_memory_headroom(tmp_path):
    gib = 1024**3
    child = group(tmp_path / 'child')
    parent = group(tmp_path, cpu='300000 100000', memory=str(4*gib), current=str(3*gib))
    assert limits(8, 16*gib, 12*gib, [child, parent]) == (3, 4*gib, gib)


def test_fractional_cpu_capacity_preserved(tmp_path):
    assert limits(4, 1000, 800, [group(tmp_path, cpu='50000 100000')])[0] == 0.5


def test_cpuset_and_no_current_memory_still_cap_availability(tmp_path):
    path = group(tmp_path, memory='1000', cpuset='1,3')
    (path / 'memory.current').unlink()
    assert limits(8, 16000, 12000, [path]) == (2, 1000, 1000)


def test_root_without_controllers_preserves_host_budget(tmp_path):
    assert limits(4, 8000, 7000, [tmp_path]) == (4, 8000, 7000)
