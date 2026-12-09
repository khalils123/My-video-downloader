"""Conservative resource budgets, including Linux container limits."""

import os
from pathlib import Path
import psutil


def profile():
    cpus = (
        len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    )
    available = psutil.virtual_memory().available
    total = psutil.virtual_memory().total
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            cpus = min(cpus, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    try:
        maximum = int(Path("/sys/fs/cgroup/memory.max").read_text())
        used = int(Path("/sys/fs/cgroup/memory.current").read_text())
        total, available = min(total, maximum), min(available, max(0, maximum - used))
    except (OSError, ValueError):
        pass
    gib = 1024**3
    max_jobs = max(1, int(os.getenv("STUDIO_MAX_CONCURRENT", "2")))
    slots = max(1, min(max_jobs, cpus // 2, int(available / (2 * gib))))
    gpu = False
    try:
        import ctranslate2

        gpu = ctranslate2.get_cuda_device_count() > 0
    except (ImportError, RuntimeError):
        pass
    if os.getenv("STUDIO_DEVICE") == "cpu":
        gpu = False
    if gpu:
        slots = 1  # Avoid model replicas exhausting unknown VRAM.
    return dict(
        cpus=cpus,
        ram_gb=round(total / gib, 2),
        available_gb=round(available / gib, 2),
        slots=slots,
        threads=max(1, min(4, cpus // slots)),
        device="cuda" if gpu else "cpu",
        compute_type="float16" if gpu else "int8",
        model=os.getenv("STUDIO_WHISPER_MODEL", "base" if total < 8 * gib else "small"),
        preset="veryfast",
        fragments=max(1, min(4, cpus)),
    )
