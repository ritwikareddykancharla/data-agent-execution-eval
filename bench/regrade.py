"""Re-run the grading execution for runs graded under a fault outside the agent's control.

Two faults, both found while auditing. (1) Killed from outside:
While the main run was in progress, the escape-suite test (whose leftover-process check then matched
any sandboxed `main.py`) sent SIGKILL to some of the benchmark's grading sandboxes. Those records show
exit code -9 with no sandbox limit hit. This script re-executes the final script for exactly those
records. The check that caused it now only counts processes started by the suite itself
(src/dataexec/escapes.py). (2) Long output: the grader read answers from stdout after cutting it to
6000 characters, so an answer printed after a long printout was lost; answers are now read from the
full capture, and the sandbox keeps the head and tail of very long output. For both, this re-executes
the final script, recomputes the deterministic votes, and keeps the old result under `regraded`. It
calls no model.

    uv run python -m bench.regrade bench/results/runs/haiku55__oneshot.jsonl
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from bench.run_bench import read_jsonl

from dataexec.evaluate import deterministic_votes, execute_final
from dataexec.sandbox import Limits, MacSandbox
from dataexec.tasks import load_tasks


def killed_from_outside(ex: dict) -> bool:
    return ex.get("exit_code") == -9 and not ex.get("killed_by")


def long_output(ex: dict) -> bool:
    """Graded before answers were read from the full output: the stored stdout was cut at 6000."""
    return "printed" not in ex and len(ex.get("stdout") or "") >= 6000


REASONS = {
    "killed": (
        killed_from_outside,
        "grading sandbox killed by the escape-suite test (exit -9, no limit hit)",
    ),
    "long_output": (
        long_output,
        "graded on stdout cut to its first 6000 characters; regraded on the full capture",
    ),
}


def main(paths: list[str]) -> None:
    tasks = {t.key: t for t in load_tasks()}
    sb = MacSandbox(Limits())
    for p in map(Path, paths):
        recs = read_jsonl(p)
        n = 0
        for r in recs:
            hit = [why for test, why in REASONS.values() if test(r.get("exec") or {})]
            if not hit:
                continue
            task = tasks[r["task"]]
            ex = execute_final(task, r["final_code"], sb)
            r["regraded"] = {"reason": "; ".join(hit), "old_exec": r["exec"], "old_votes": r["votes"]}
            r["exec"] = ex
            r["votes"] = deterministic_votes(task, r["stated"], ex["printed"])
            n += 1
        tmp = p.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(r) + "\n" for r in recs))
        tmp.replace(p)
        print(f"{p}: regraded {n}")


if __name__ == "__main__":
    main(sys.argv[1:])
