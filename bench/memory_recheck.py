"""Re-execute every graded final script under the footprint-based watchdog and compare.

The main benchmark ran with a watchdog that measured resident set size (RSS). On macOS RSS leaves out
compressed pages, so a script holding more than the memory limit could avoid being killed. This
script runs each recorded final script again with the current watchdog (physical footprint) and
records how many are killed for memory, the peak footprint, and whether the official execution
verdict changes. It reads the run records and does not modify them, and it calls no model.

    uv run python -m bench.memory_recheck            # writes bench/results/memory_recheck.json
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bench.run_bench import read_jsonl

from dataexec.evaluate import deterministic_votes, execute_final
from dataexec.sandbox import Limits, MacSandbox
from dataexec.tasks import load_tasks

RUNS = Path(__file__).parent / "results" / "runs"
OUT = Path(__file__).parent / "results" / "memory_recheck.json"
WORKERS = 4


def main() -> None:
    tasks = {t.key: t for t in load_tasks()}
    lim = Limits()
    sb = MacSandbox(lim)
    jobs = []
    for p in sorted(RUNS.glob("*.jsonl")):
        for r in read_jsonl(p):
            if (r.get("final_code") or "").strip():
                jobs.append((p.stem, r))

    def one(job: tuple[str, dict]) -> dict:
        cfg, r = job
        t = tasks[r["task"]]
        ex = execute_final(t, r["final_code"], sb)
        new = deterministic_votes(t, r.get("stated") or {}, ex["printed"])["exec_string"]["correct"]
        return {
            "config": cfg,
            "task": r["task"],
            "repeat": r["repeat"],
            "killed_by": ex["killed_by"],
            "peak_mb": ex["peak_rss_mb"],
            "old_exec": r["votes"]["exec_string"]["correct"],
            "new_exec": new,
        }

    with ThreadPoolExecutor(WORKERS) as pool:
        rows = list(pool.map(one, jobs))
    changed = [x for x in rows if x["old_exec"] != x["new_exec"]]
    peaks = sorted(x["peak_mb"] for x in rows)
    out = {
        "limit_mb": lim.mem_mb,
        "measure": "physical footprint (proc_pid_rusage RUSAGE_INFO_V4), summed over the process tree",
        "scripts_rerun": len(rows),
        "memory_kills": sum(x["killed_by"] == "memory_limit" for x in rows),
        "other_kills": {
            k: sum(x["killed_by"] == k for x in rows) for k in {x["killed_by"] for x in rows} if k
        },
        "peak_mb_max": peaks[-1] if peaks else None,
        "peak_mb_p99": peaks[int(0.99 * (len(peaks) - 1))] if peaks else None,
        "verdict_changed": len(changed),
        "changed": changed,
    }
    OUT.write_text(json.dumps(out, indent=1) + "\n")
    print({k: v for k, v in out.items() if k != "changed"})
    for x in changed:
        print(x)


if __name__ == "__main__":
    main()
