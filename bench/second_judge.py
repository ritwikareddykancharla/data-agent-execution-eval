"""Does a stronger judge close the gap? Claude Sonnet 5.5 as the with-reference judge on a subset.

Subset, from the two run-and-revise configurations (where the stated answer is the agent's own
reading of its output, so the judge's job is the one a reading grader is used for in practice):
every run where the Haiku 5.5 judge and execution disagree, plus a fixed-seed random sample of runs
where they agree. Writes bench/results/judges/sonnet55__<model>__revise.jsonl; analyze.py compares
the two judges on exactly these runs.

    uv run python -m bench.second_judge --agree-sample 60 --budget 9.5
"""

from __future__ import annotations

import argparse
import random

from bench.analyze import attach_judges, load_runs, vote
from bench.run_bench import JUDGES, Budget, run_judges

from dataexec.paths import RUNS
from dataexec.tasks import load_tasks

SONNET = "us.anthropic.claude-sonnet-5-5"
SEED = 20261213


def subset(agree_sample: int) -> dict[str, set[tuple[str, int]]]:
    runs = load_runs()
    attach_judges(runs)
    out: dict[str, set[tuple[str, int]]] = {}
    for (model_s, arm), rs in sorted(runs.items()):
        if arm != "revise":
            continue
        dis, agree = [], []
        for r in rs:
            j = vote(r, "judge_ref", "haiku55")
            if j is None:
                continue
            (dis if j != r["votes"]["exec_string"]["correct"] else agree).append((r["task"], r["repeat"]))
        agree.sort()
        rng = random.Random(f"{SEED}|{model_s}|{arm}")
        out[f"{model_s}__{arm}"] = set(dis) | set(rng.sample(agree, min(agree_sample, len(agree))))
        print(
            f"{model_s}/{arm}: {len(dis)} disagreements + {min(agree_sample, len(agree))} sampled agreements"
        )
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agree-sample", type=int, default=60)
    ap.add_argument("--budget", type=float, default=9.5)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    sets = subset(args.agree_sample)
    n = sum(len(s) for s in sets.values())
    print(f"{n} Sonnet judge calls planned")
    if args.dry_run:
        return
    tasks = load_tasks()
    budget = Budget(args.budget)
    for stem, only in sets.items():
        run_judges(tasks, [RUNS / f"{stem}.jsonl"], SONNET, budget, JUDGES, kinds=("judge_ref",), only=only)


if __name__ == "__main__":
    main()
