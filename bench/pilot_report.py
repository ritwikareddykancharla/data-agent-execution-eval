"""Summarise the pilot and project the cost of the main plan; writes bench/results/pilot.json."""

from __future__ import annotations

import json
from collections import defaultdict

from bench.run_bench import RESULTS, read_jsonl

N_TASKS, K = 257, 3


def main() -> None:
    runs = RESULTS / "pilot" / "runs"
    judges = RESULTS / "pilot" / "judges"
    per_cfg = {}
    for p in sorted(runs.glob("*.jsonl")):
        rs = read_jsonl(p)
        per_cfg[p.stem] = {"runs": len(rs), "mean_cost_usd": sum(r["cost_usd"] for r in rs) / len(rs)}
    jcost: dict[str, list[float]] = defaultdict(list)
    unparsed = 0
    for p in sorted(judges.glob("*.jsonl")):
        for r in read_jsonl(p):
            jcost[p.stem.split("__")[0]].append(r["cost_usd"])
            unparsed += r.get("correct") is None
    jmean = {k: sum(v) / len(v) for k, v in jcost.items()}
    spent = sum(r["cost_usd"] for p in (RESULTS / "pilot").rglob("*.jsonl") for r in read_jsonl(p))
    agent_proj = sum(c["mean_cost_usd"] for c in per_cfg.values()) * N_TASKS * K
    judge_proj = jmean.get("haiku55", 0.0) * 2 * N_TASKS * K * len(per_cfg)
    out = {
        "tasks": 5,
        "configs": per_cfg,
        "judge_mean_cost_usd": jmean,
        "judge_unparsed": unparsed,
        "spent_usd": spent,
        "projection": {
            "plan": f"{len(per_cfg)} model/arm configurations x {N_TASKS} tasks x k={K}, two Haiku 5.5 judges per run",
            "agents_usd": agent_proj,
            "judges_usd": judge_proj,
            "total_usd": agent_proj + judge_proj,
        },
        "note": "The first pilot judge pass used max_tokens=600 and cut off most verdicts; it is kept in "
        "pilot/judges_v1_truncated and counted in spend. A second pass at 2000 cut off 4 of 40 and was discarded (its cost, from the running total, is in extra_spend.json). The cap was raised to 4000.",
    }
    (RESULTS / "pilot.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out["projection"], indent=1), "spent", round(spent, 4), "unparsed", unparsed)


if __name__ == "__main__":
    main()
