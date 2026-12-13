"""Re-judge the runs whose judge saw only part of the stated answer.

Found in the hand audit: the judge was shown the agent's "Final answer:" line, and when an agent put
one answer on that line and the rest on the next lines, the judge saw only the first and failed the
run for a missing value that the string match (which reads the whole message) had found. The judge
input now includes every stated answer (dataexec.evaluate.stated_for_judge). This moves the old
verdicts for exactly those runs to bench/results/judges/superseded/ and judges them again.

    uv run python -m bench.rejudge_partial --budget 9.5
"""

from __future__ import annotations

import argparse
import json

from bench.run_bench import JUDGES, Budget, read_jsonl, run_judges

from dataexec.grading import extract_answers
from dataexec.paths import RUNS
from dataexec.tasks import load_tasks

JUDGE = "us.anthropic.claude-haiku-5-5"


def affected(run: dict) -> bool:
    line = run.get("stated_line") or ""
    return bool(line) and not set(run.get("stated") or {}) <= set(extract_answers(line))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=float, default=9.5)
    args = ap.parse_args()
    tasks = load_tasks()
    budget = Budget(args.budget)
    sup = JUDGES / "superseded"
    sup.mkdir(exist_ok=True)
    for rf in sorted(RUNS.glob("*__*.jsonl")):
        keys = {(r["task"], r["repeat"]) for r in read_jsonl(rf) if affected(r)}
        jf = JUDGES / f"haiku55__{rf.stem}.jsonl"
        recs = read_jsonl(jf)
        keep = [j for j in recs if (j["task"], j["repeat"]) not in keys]
        old = [j for j in recs if (j["task"], j["repeat"]) in keys]
        if old:
            with (sup / jf.name).open("a") as f:
                f.writelines(json.dumps(j) + "\n" for j in old)
            jf.write_text("".join(json.dumps(j) + "\n" for j in keep))
        print(f"{rf.stem}: {len(keys)} runs, {len(old)} verdicts superseded")
        run_judges(tasks, [rf], JUDGE, budget, JUDGES, only=keys)


if __name__ == "__main__":
    main()
