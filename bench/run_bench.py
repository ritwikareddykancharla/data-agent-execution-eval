"""Run the agents, execute their final scripts, and run the judges.

Stage ``agents``: for each (model, arm, task, repeat) run the agent, execute its final script in a
fresh sandbox, apply the deterministic graders, and append one JSON line to
bench/results/runs/<model>__<arm>.jsonl. Resumable: finished keys are skipped.

Stage ``judges``: for each recorded run, call the judge model with and without the reference and
append to bench/results/judges/<judge>__<model>__<arm>.jsonl.

Every call's cost is computed from Bedrock's token counts; the run stops before ``--budget``
(USD, all spend recorded under bench/results/ including the pilot).

    python -m bench.run_bench --plan pilot
    python -m bench.run_bench --plan main --budget 9.5
"""

from __future__ import annotations

import argparse
import json
import os
import threading
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from dataexec.agents import run_agent
from dataexec.evaluate import deterministic_votes, execute_final, judge, stated_for_judge
from dataexec.llm import BedrockClient, LLMClient
from dataexec.paths import RESULTS, RUNS
from dataexec.sandbox import Limits, MacSandbox
from dataexec.tasks import Task, load_tasks

JUDGES = RESULTS / "judges"
SHORT = {
    "us.anthropic.claude-haiku-5-5": "haiku55",
    "us.anthropic.claude-sonnet-5-5": "sonnet55",
    "qwen.qwen3-32b-v1:0": "qwen32b",
    "qwen.qwen3-235b-a22b-2507-v1:0": "qwen235",
}
PILOT_IDS = [0, 5, 70, 175, 415]
_lock = threading.Lock()


def short(model: str) -> str:
    return SHORT.get(model, model.replace("/", "_").replace(":", "_"))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def append_jsonl(path: Path, rec: dict[str, Any]) -> None:
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps(rec) + "\n")


def spent() -> float:
    total = 0.0
    for p in (
        list(RUNS.glob("*.jsonl"))
        + list(JUDGES.rglob("*.jsonl"))
        + list((RESULTS / "pilot").rglob("*.jsonl"))
    ):
        for r in read_jsonl(p):
            total += float(r.get("cost_usd", 0.0))
    return total


class Budget:
    def __init__(self, cap: float) -> None:
        self.cap = cap
        self.used = spent()
        self.lock = threading.Lock()

    def add(self, x: float) -> None:
        with self.lock:
            self.used += x

    def ok(self, reserve: float = 0.0) -> bool:
        with self.lock:
            return self.used + reserve < self.cap


def agent_job(task: Task, arm: str, client: LLMClient, repeat: int, max_runs: int) -> dict[str, Any]:
    sb = MacSandbox(Limits())
    run = run_agent(task, arm, client, repeat, sandbox=sb, max_runs=max_runs).as_dict()
    ex = execute_final(task, run["final_code"], sb)
    run["exec"] = ex
    run["votes"] = deterministic_votes(task, run["stated"], ex["printed"])
    run["expected"] = [list(x) for x in task.expected]
    run["level"] = task.level
    return run


def run_agents(
    tasks: list[Task],
    models: list[str],
    arms: list[str],
    k: int,
    out_dir: Path,
    budget: Budget,
    max_runs: int,
) -> None:
    jobs = []
    for model in models:
        client = BedrockClient(model)
        for arm in arms:
            path = out_dir / f"{short(model)}__{arm}.jsonl"
            done = {(r["task"], r["repeat"]) for r in read_jsonl(path) if r.get("stop") != "error"}
            for rep in range(k):
                for t in tasks:
                    if (t.key, rep) not in done:
                        jobs.append((t, arm, client, rep, path))
    print(f"{len(jobs)} agent runs to do; spent so far ${budget.used:.3f} of ${budget.cap}")
    with ThreadPoolExecutor(max_workers=int(os.getenv("DX_WORKERS", "6"))) as pool:
        futs = {}
        for t, arm, client, rep, path in jobs:
            futs[pool.submit(_guarded, budget, agent_job, t, arm, client, rep, max_runs)] = path
        for n, fut in enumerate(as_completed(futs), 1):
            rec = fut.result()
            if rec is None:
                continue
            budget.add(rec["cost_usd"])
            append_jsonl(futs[fut], rec)
            if n % 25 == 0:
                print(f"  {n}/{len(jobs)} runs, ${budget.used:.3f}", flush=True)


def _guarded(budget: Budget, fn, *args):  # type: ignore[no-untyped-def]
    if not budget.ok(reserve=0.05):
        return None
    return fn(*args)


def judge_job(task: Task, run: dict[str, Any], client: LLMClient, kind: str) -> dict[str, Any]:
    res = judge(task, run["final_code"], stated_for_judge(run), client, with_reference=(kind == "judge_ref"))
    return {"task": run["task"], "repeat": run["repeat"], "kind": kind, **res}


def run_judges(
    tasks: list[Task],
    run_files: Iterable[Path],
    judge_model: str,
    budget: Budget,
    out_dir: Path,
    kinds: tuple[str, ...] = ("judge_ref", "judge_noref"),
    only: set[tuple[str, int]] | None = None,
) -> None:
    by_key = {t.key: t for t in tasks}
    client = BedrockClient(judge_model)
    jobs = []
    for rf in run_files:
        out = out_dir / f"{short(judge_model)}__{rf.stem}.jsonl"
        done = {(r["task"], r["repeat"], r["kind"]) for r in read_jsonl(out) if r.get("correct") is not None}
        for run in read_jsonl(rf):
            if run["task"] not in by_key or (only is not None and (run["task"], run["repeat"]) not in only):
                continue
            for kind in kinds:
                if (run["task"], run["repeat"], kind) not in done:
                    jobs.append((by_key[run["task"]], run, kind, out))
    print(f"{len(jobs)} judge calls to do with {judge_model}; spent ${budget.used:.3f}")
    with ThreadPoolExecutor(max_workers=int(os.getenv("DX_WORKERS", "6"))) as pool:
        futs = {
            pool.submit(_guarded, budget, judge_job, t, run, client, kind): out for t, run, kind, out in jobs
        }
        for n, fut in enumerate(as_completed(futs), 1):
            rec = fut.result()
            if rec is None:
                continue
            budget.add(rec["cost_usd"])
            append_jsonl(futs[fut], rec)
            if n % 100 == 0:
                print(f"  {n}/{len(jobs)} judge calls, ${budget.used:.3f}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", choices=["pilot", "main"], required=True)
    ap.add_argument("--models", default="us.anthropic.claude-haiku-5-5")
    ap.add_argument("--arms", default="oneshot,revise")
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--limit", type=int, default=0, help="first N tasks only")
    ap.add_argument("--stage", choices=["agents", "judges", "all"], default="all")
    ap.add_argument("--judge-model", default="us.anthropic.claude-haiku-5-5")
    ap.add_argument("--budget", type=float, default=9.5)
    ap.add_argument("--max-runs", type=int, default=6)
    args = ap.parse_args()

    tasks = load_tasks()
    models = [m for m in args.models.split(",") if m]
    arms = [a for a in args.arms.split(",") if a]
    budget = Budget(args.budget)
    if args.plan == "pilot":
        tasks = [t for t in tasks if t.id in PILOT_IDS]
        out_runs, out_judges, k = RESULTS / "pilot" / "runs", RESULTS / "pilot" / "judges", 1
    else:
        if args.limit:
            tasks = tasks[: args.limit]
        out_runs, out_judges, k = RUNS, JUDGES, args.k
    if args.stage in ("agents", "all"):
        run_agents(tasks, models, arms, k, out_runs, budget, args.max_runs)
    if args.stage in ("judges", "all"):
        files = [out_runs / f"{short(m)}__{a}.jsonl" for m in models for a in arms]
        run_judges(tasks, [f for f in files if f.exists()], args.judge_model, budget, out_judges)
    print(f"done; total recorded spend ${spent():.3f}")


if __name__ == "__main__":
    main()
