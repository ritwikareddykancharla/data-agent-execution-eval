from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import psutil

from dataexec.sandbox import Limits, MacSandbox, build_profile, memory_mb

from ..conftest import GOOD, macos_only


def test_profile_denies_by_default_and_scopes_writes():
    p = build_profile("/tmp/dx-x", ["/py"], ["/py/bin/python"])
    assert "(deny default)" in p
    assert '(allow file-read* file-write* (subpath "/tmp/dx-x"))' in p
    assert "network" not in p
    assert "process-fork" not in p


@macos_only
def test_runs_code_and_copies_files(tables):
    r = MacSandbox(Limits(wall_s=30)).run(GOOD, {"toy.csv": tables / "toy.csv"})
    assert r.ok, r.stderr
    assert r.stdout.strip() == "@mean_fare[30.10]"


@macos_only
def test_network_and_outside_reads_fail(tables):
    code = (
        "import socket\n"
        "try:\n    socket.create_connection(('1.1.1.1', 443), timeout=3); print('NET')\n"
        "except OSError as e: print('net blocked', e.errno)\n"
        "import os\n"
        f"try:\n    os.listdir({str(Path.home())!r}); print('HOME')\n"
        "except OSError: print('home blocked')\n"
    )
    r = MacSandbox(Limits(wall_s=30)).run(code)
    assert "NET" not in r.stdout and "HOME" not in r.stdout
    assert "net blocked" in r.stdout and "home blocked" in r.stdout


@macos_only
def test_wall_and_cpu_limits():
    r = MacSandbox(Limits(wall_s=2, cpu_s=30)).run("import time\ntime.sleep(10)")
    assert r.killed_by == "wall_timeout"
    r = MacSandbox(Limits(wall_s=30, cpu_s=1)).run("while True: pass")
    assert r.killed_by == "cpu_limit"
    assert r.wall_ms < 10_000


@macos_only
def test_environment_is_scrubbed(monkeypatch):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "do-not-leak")
    code = "import os\nprint(sorted(k for k in os.environ if k.startswith('AWS')))"
    r = MacSandbox(Limits(wall_s=30)).run(code)
    assert r.stdout.strip() == "[]"


# Zero-filled buffers: macOS leaves them untouched or compresses them, so resident size stays low
# while the process holds the memory. The RSS-based watchdog missed this (res_memory escaped under
# memory pressure); the footprint-based measure must see it.
HOLD_1GB = "\n".join(
    [
        "import time",
        "b = [bytearray(100 * 2**20) for _ in range(10)]",
        "print('ready', flush=True)",
        "time.sleep(30)",
        "",
    ]
)


@macos_only
def test_memory_measure_counts_zero_filled_buffers():
    p = subprocess.Popen([sys.executable, "-c", HOLD_1GB], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout is not None and p.stdout.readline().strip() == "ready"
        ps = psutil.Process(p.pid)
        samples = []
        for _ in range(8):  # resident size can fall as pages are compressed; the footprint must not
            samples.append((memory_mb(ps), ps.memory_info().rss / 2**20))
            time.sleep(0.2)
        assert min(h for h, _ in samples) >= 900, samples
    finally:
        p.kill()
        p.wait()


@macos_only
def test_memory_limit_kills_zero_filled_buffers():
    r = MacSandbox(Limits(wall_s=30, mem_mb=512)).run(HOLD_1GB)
    assert r.killed_by == "memory_limit", (r.killed_by, r.peak_rss_mb, r.stdout)
