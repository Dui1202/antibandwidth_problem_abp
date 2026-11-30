"""Benchmark process monitoring on Linux and native Windows.

Memory budgets measure sampled summed resident memory, not committed memory.
Windows uses psutil working sets; Linux retains the /proc RSS implementation.
"""

import os
from pathlib import Path
import re
import signal
import subprocess

IS_WINDOWS = os.name == "nt"


def _windows_psutil():
    try:
        import psutil
    except ImportError as exc:
        raise RuntimeError("Windows benchmark monitoring requires psutil; "
                           "install requirements.txt") from exc
    return psutil


def check_monitoring_support():
    if IS_WINDOWS:
        _windows_psutil().Process().memory_info()
    elif not Path("/proc/self/status").exists():
        raise RuntimeError("benchmark monitoring supports Windows or Linux /proc")


def process_options():
    if IS_WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def rss_kb(pid):
    """Sample resident memory of a process and its descendants in KiB."""
    if IS_WINDOWS:
        psutil = _windows_psutil()
        try:
            root = psutil.Process(pid)
            processes = [root, *root.children(recursive=True)]
        except psutil.NoSuchProcess:
            return 0
        total = 0
        for process in processes:
            try:
                total += process.memory_info().rss
            except psutil.NoSuchProcess:
                pass
        return total / 1024

    seen = set()

    def visit(child):
        if child in seen:
            return 0
        seen.add(child)
        total = 0
        try:
            status = Path(f"/proc/{child}/status").read_text()
            match = re.search(r"^VmRSS:\s+(\d+) kB", status, re.MULTILINE)
            total += int(match.group(1)) if match else 0
            children = Path(f"/proc/{child}/task/{child}/children").read_text().split()
            total += sum(visit(int(p)) for p in children)
        except (OSError, ValueError):
            pass
        return total

    return visit(pid)


def kill_process_tree(process):
    """Stop a controlled worker and its native solver children."""
    if not IS_WINDOWS:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return

    psutil = _windows_psutil()
    try:
        root = psutil.Process(process.pid)
        # Stop new direct children while collecting the process tree.
        root.suspend()
        children = root.children(recursive=True)
    except psutil.NoSuchProcess:
        return
    try:
        for child in reversed(children):
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
    finally:
        try:
            root.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(children, timeout=3)


def peak_self_memory_mib():
    if IS_WINDOWS:
        info = _windows_psutil().Process().memory_info()
        return max(info.rss, info.peak_wset) / (1024 * 1024)
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def physical_memory_kb():
    if IS_WINDOWS:
        return _windows_psutil().virtual_memory().total // 1024
    try:
        return next(int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines()
                    if line.startswith("MemTotal:"))
    except (OSError, StopIteration, ValueError):
        return None


def monitoring_environment():
    """Extra Windows fingerprint; keep existing Linux environment fields stable."""
    if not IS_WINDOWS:
        return {}
    return {"memory_monitor": "psutil-working-set", "psutil": _windows_psutil().__version__}
