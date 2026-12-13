from __future__ import annotations

from pathlib import Path

from dataexec.sandbox import Limits, MacSandbox, build_profile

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
