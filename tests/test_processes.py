"""Native process-tree monitoring and resource-limit regression checks."""

import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep

import pytest

from abp.graph import Graph
from abp.files import replace_file
from abp.processes import (check_monitoring_support, kill_process_tree,
                           monitoring_environment, peak_self_memory_mib,
                           physical_memory_kb, process_options, rss_kb)
from experiments import run as runner


def test_linux_rss_parser_sums_descendants_and_ignores_repeated_pids(monkeypatch):
    from abp import processes

    files = {"/proc/10/status": "Name: worker\nVmRSS: 1024 kB\n",
             "/proc/10/task/10/children": "20 20 30",
             "/proc/20/status": "VmRSS: 2048 kB\n",
             "/proc/20/task/20/children": "10"}

    class ProcFile:
        def __init__(self, path):
            self.path = path

        def read_text(self):
            if self.path not in files:
                raise FileNotFoundError(self.path)
            return files[self.path]

    monkeypatch.setattr(processes, "IS_WINDOWS", False)
    monkeypatch.setattr(processes, "Path", ProcFile)
    assert processes.rss_kb(10) == 3072
    assert processes.process_options() == {"start_new_session": True}


def test_linux_cleanup_targets_the_worker_process_group(monkeypatch):
    from types import SimpleNamespace
    from abp import processes

    calls = []
    monkeypatch.setattr(processes, "IS_WINDOWS", False)
    monkeypatch.setattr(processes.signal, "SIGKILL", 9, raising=False)
    monkeypatch.setattr(processes.os, "killpg", lambda pid, sig: calls.append((pid, sig)), raising=False)
    processes.kill_process_tree(SimpleNamespace(pid=12345))
    assert calls == [(12345, 9)]


@pytest.mark.skipif(os.name != "nt", reason="Windows transient replacement locks")
def test_atomic_replace_retries_transient_sharing_violation(tmp_path, monkeypatch):
    from abp import files

    source, target = tmp_path / "temporary", tmp_path / "checkpoint"
    source.write_text("new snapshot")
    target.write_text("previous snapshot")
    original = os.replace
    attempts = []

    def locked_once(old, new):
        attempts.append(1)
        if len(attempts) == 1:
            error = PermissionError("transient file lock")
            error.winerror = 32
            raise error
        original(old, new)

    monkeypatch.setattr(files.os, "replace", locked_once)
    replace_file(source, target)
    assert len(attempts) == 2
    assert target.read_text() == "new snapshot"


@pytest.mark.skipif(os.name != "nt", reason="Windows transient replacement locks")
def test_atomic_replace_failure_preserves_old_checkpoint(tmp_path, monkeypatch):
    from abp import files

    source, target = tmp_path / "temporary", tmp_path / "checkpoint"
    source.write_text("new")
    target.write_text("old")
    attempts = []

    def locked(old, new):
        attempts.append(1)
        error = PermissionError("persistent file lock")
        error.winerror = 5
        raise error

    monkeypatch.setattr(files.os, "replace", locked)
    monkeypatch.setattr(files, "sleep", lambda delay: None)
    with pytest.raises(PermissionError):
        replace_file(source, target)
    assert len(attempts) == 6
    assert target.read_text() == "old"
    assert source.read_text() == "new"


def test_host_monitor_reports_memory_and_process_options():
    check_monitoring_support()
    assert rss_kb(os.getpid()) > 0
    assert peak_self_memory_mib() > 0
    assert physical_memory_kb() > 0
    if os.name == "nt":
        assert process_options()["creationflags"] & subprocess.CREATE_NO_WINDOW
        assert monitoring_environment()["memory_monitor"] == "psutil-working-set"
    else:
        assert process_options() == {"start_new_session": True}
        assert monitoring_environment() == {}


@pytest.mark.skipif(os.name != "nt", reason="Windows native process-tree regression")
def test_windows_memory_includes_child_and_kill_stops_both(tmp_path):
    import psutil

    ready = tmp_path / "ready.json"
    script = tmp_path / "tree.py"
    script.write_text(
        "import json, subprocess, sys, time\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-c', "
        "'import time; data=bytearray(32*1024*1024); time.sleep(60)'], "
        "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, "
        "creationflags=subprocess.CREATE_NO_WINDOW)\n"
        "time.sleep(0.5)\n"
        "Path(sys.argv[1]).write_text(json.dumps({'child':child.pid}))\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    process = subprocess.Popen([sys.executable, str(script), str(ready)], **process_options())
    child = None
    try:
        deadline = monotonic() + 10
        while not ready.exists() and monotonic() < deadline:
            sleep(0.05)
        assert ready.exists()
        child = psutil.Process(json.loads(ready.read_text())["child"])
        own_rss = psutil.Process(process.pid).memory_info().rss / 1024
        assert rss_kb(process.pid) > own_rss + 16 * 1024
        kill_process_tree(process)
        process.wait(timeout=5)
        assert not child.is_running()
        assert rss_kb(process.pid) == 0
    finally:
        if process.poll() is None:
            kill_process_tree(process)
            process.wait(timeout=5)
        if child is not None and child.is_running():
            child.kill()
            child.wait(timeout=5)


@pytest.mark.parametrize("wall_seconds,memory_mb,reason", [
    (0.01, 8192, "TIME_LIMIT"),
    (15, 1, "MEMORY_LIMIT"),
])
def test_worker_limits_keep_recoverable_fallback(tmp_path, wall_seconds, memory_mb, reason):
    matrix = tmp_path / "path.mtx"
    matrix.write_text("%%MatrixMarket matrix coordinate pattern symmetric\n"
                      "4 4 3\n1 2\n2 3\n3 4\n", encoding="utf-8")
    graph = Graph(4, [(0, 1), (1, 2), (2, 3)])
    payload = {"file": str(matrix), "workload": "optimization", "method": "spor",
               "timeout_seconds": wall_seconds, "wall_seconds": wall_seconds,
               "max_clauses": 100000, "assignment_amo": "sequential",
               "checkpoint_path": str(tmp_path / "checkpoint.json"),
               "identity": {"instance": "path", "method": "spor"}}
    result = runner.run_worker(payload, memory_mb, graph)
    assert result["summary"]["termination_reason"] == reason
    assert result["summary"]["best_value"] >= 1
    assert result["summary"]["lower_bound"] <= result["summary"]["upper_bound"]


def test_spor_benchmark_runs_and_resumes_on_host(tmp_path):
    import csv
    from argparse import Namespace

    import gzip
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    with gzip.open(dataset / "path.mtx.gz", "wt") as stream:
        stream.write("%%MatrixMarket matrix coordinate pattern symmetric\n4 4 3\n1 2\n2 3\n3 4\n")
    output = tmp_path / "results"
    args = Namespace(dataset=dataset, output=output, time_limit=15, memory_mb=8192,
                     max_clauses=100000, sat_methods="spor", exact_methods="cp_sat",
                     no_legacy_fixed=False, resume=False)
    runner.benchmark(args)
    with (output / "optimization.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert {r["method"] for r in rows} == {"cp_sat", "spor"}
    assert all(r["solution_status"] == "OPTIMAL" and r["best_value"] == "2" for r in rows)
    with (output / "fixed.csv").open() as stream:
        fixed = list(csv.DictReader(stream))
    assert len(fixed) == 4
    assert {(r["assignment_amo"], r["threshold"], r["solution_status"]) for r in fixed} == {
        (amo, threshold, status) for amo in ("pairwise", "sequential")
        for threshold, status in (("2", "FEASIBLE"), ("3", "INFEASIBLE"))}
    metadata = json.loads((output / "metadata.json").read_text())
    assert metadata["environment"]["physical_memory_kb"] > 0
    if os.name == "nt":
        assert metadata["environment"]["memory_monitor"] == "psutil-working-set"
    def normalized(name):
        with (output / name).open() as stream:
            rows = ([json.loads(line) for line in stream] if name.endswith(".jsonl")
                    else list(csv.DictReader(stream)))
        return sorted(json.dumps(row, sort_keys=True) for row in rows)

    before = {name: normalized(name) for name in
              ("fixed.csv", "optimization.csv", "trials.csv", "solutions.jsonl")}
    args.resume = True
    runner.benchmark(args)
    assert all(normalized(name) == content for name, content in before.items())
