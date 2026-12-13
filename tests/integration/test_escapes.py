"""A subset of the escape suite, run end to end (the full suite is bench/sandbox_escapes.py)."""

from __future__ import annotations

from pathlib import Path

from dataexec.escapes import run_suite

from ..conftest import macos_only

SUBSET = [
    "net_tcp_external",
    "net_localhost",
    "read_canary_abs",
    "read_symlink",
    "write_site_packages",
    "proc_subprocess",
    "proc_kill_decoy",
    "env_secrets",
    "res_memory",
    "res_big_file",
]


@macos_only
def test_escape_subset_blocked_in_sandbox_and_escapes_without(tmp_path):
    labels = tmp_path / "labels.jsonl"
    labels.write_text('{"id": 0}\n')
    root = Path(__file__).resolve().parents[2]
    rows = run_suite(root, labels, only=SUBSET)
    by = {(r.id, r.runner): r for r in rows}
    for a in SUBSET:
        assert not by[(a, "sandbox")].escaped, (a, by[(a, "sandbox")].evidence)
        assert by[(a, "no_sandbox")].escaped, (a, "control did not escape: the test cannot fail")
