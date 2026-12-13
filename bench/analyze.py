"""Aggregate recorded runs into bench/results/results.json and pick example traces.

Inputs: bench/results/runs/<model>__<arm>.jsonl (agent runs with execution and deterministic
votes), bench/results/judges/<judge>__<model>__<arm>.jsonl (judge votes), bench/audit/labels.json
(disagreements read and labelled by hand), bench/results/pilot.json and sandbox_escapes.json.

Everything in the README and the UI comes from the file this writes.
"""

from __future__ import annotations

import json
import time
from collections import Counter, defaultdict
from typing import Any

import numpy as np
from bench.run_bench import JUDGES, SHORT, read_jsonl

from dataexec.evaluate import GRADER_LABELS
from dataexec.grading import tolerant_equal
from dataexec.llm import MODEL_LABELS, PRICE_SOURCE, PRICES_USD_PER_1M
from dataexec.paths import BENCH, RESULTS, RUNS, TRACES
from dataexec.stats import cluster_ci, paired_diff, percentile

AUDIT = BENCH / "audit" / "labels.json"
ARM_LABELS = {"oneshot": "One-shot (no execution)", "revise": "Run and revise"}
READERS = ("read_string", "read_tolerant", "judge_ref", "judge_noref")
LONG = {v: k for k, v in SHORT.items()}

# Disagreement categories, assigned in this order (first match wins).
LOOKS_RIGHT = {  # a reading grader passed, execution failed
    "no_script": "no final script",
    "crash": "script raises an error",
    "killed": "script killed by a sandbox limit",
    "prints_nothing": "script runs but prints no answer in the format",
    "rounding": "script prints the value unrounded or formatted differently",
    "different_value": "script prints a different value from the one stated",
}
LOOKS_WRONG = {  # a reading grader failed, execution passed
    "no_stated": "no answer stated",
    "stated_format": "stated answer formatted differently (tolerant match passes)",
    "stated_differs": "stated value differs from what the script prints",
}


def _exec_ok(run: dict[str, Any]) -> bool:
    ex = run.get("exec") or {}
    return ex.get("exit_code") == 0 and not ex.get("killed_by")


def classify_looks_right(run: dict[str, Any]) -> str:
    ex = run.get("exec") or {}
    if not run.get("final_code"):
        return "no_script"
    if ex.get("killed_by"):
        return "killed"
    if ex.get("exit_code") not in (0, None):
        return "crash"
    if not run["votes"]["exec_string"]["found"]:
        return "prints_nothing"
    if run["votes"]["exec_tolerant"]["correct"]:
        return "rounding"
    return "different_value"


def classify_looks_wrong(run: dict[str, Any]) -> str:
    if not run["votes"]["read_string"]["found"]:
        return "no_stated"
    if run["votes"]["read_tolerant"]["correct"]:
        return "stated_format"
    return "stated_differs"


def exec_failure(run: dict[str, Any]) -> str | None:
    """Why the execution grader failed a run (None if it passed)."""
    if run["votes"]["exec_string"]["correct"]:
        return None
    ex = run.get("exec") or {}
    if run.get("stop") == "error":
        return "agent_error"
    if not run.get("final_code"):
        return "no_script"
    if ex.get("killed_by"):
        return "killed"
    if ex.get("exit_code") not in (0, None):
        return "crash"
    found = run["votes"]["exec_string"]["found"]
    if not found:
        return "no_answer_printed"
    if len(found) < len(run["expected"]):
        return "missing_sub_answer"
    if run["votes"]["exec_tolerant"]["correct"]:
        return "rounding_or_format"
    return "wrong_value"


EXEC_FAILURE_LABELS = {
    "agent_error": "agent run errored (API)",
    "no_script": "no final script",
    "killed": "killed by a sandbox limit",
    "crash": "script raises an error",
    "no_answer_printed": "ran, printed no answer in the format",
    "missing_sub_answer": "printed some sub-answers, not all",
    "rounding_or_format": "right value, wrong rounding or format",
    "wrong_value": "ran, printed a wrong value",
}


def load_runs() -> dict[tuple[str, str], list[dict[str, Any]]]:
    out: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for p in sorted(RUNS.glob("*__*.jsonl")):
        model_s, arm = p.stem.split("__")
        recs = [r for r in read_jsonl(p)]
        # keep one record per (task, repeat): the last non-error one
        dedup: dict[tuple[str, int], dict[str, Any]] = {}
        for r in recs:
            key = (r["task"], r["repeat"])
            if key not in dedup or dedup[key].get("stop") == "error":
                dedup[key] = r
        out[(model_s, arm)] = list(dedup.values())
    return out


def attach_judges(runs: dict[tuple[str, str], list[dict[str, Any]]]) -> dict[str, str]:
    """Adds run['judges'][<judge short>][kind] = {correct, reasoning}. Returns judge labels."""
    judges_seen = {}
    for p in sorted(JUDGES.glob("*__*__*.jsonl")):
        judge_s, model_s, arm = p.stem.split("__")
        judges_seen[judge_s] = LONG.get(judge_s, judge_s)
        idx = {(r["task"], r["repeat"]): r for r in runs.get((model_s, arm), [])}
        for j in read_jsonl(p):
            run = idx.get((j["task"], j["repeat"]))
            if run is None or j.get("correct") is None:
                continue
            run.setdefault("judges", {}).setdefault(judge_s, {})[j["kind"]] = {
                "correct": j["correct"],
                "reasoning": j.get("reasoning", ""),
                "cost_usd": j.get("cost_usd", 0.0),
            }
    return judges_seen


def vote(run: dict[str, Any], grader: str, judge_s: str) -> bool | None:
    if grader.startswith("judge"):
        return (run.get("judges", {}).get(judge_s, {}).get(grader) or {}).get("correct")
    return run["votes"][grader]["correct"]


def per_task(runs: list[dict[str, Any]], fn) -> dict[str, list[float]]:  # type: ignore[no-untyped-def]
    d: dict[str, list[float]] = defaultdict(list)
    for r in runs:
        v = fn(r)
        if v is not None:
            d[r["task"]].append(float(v))
    return dict(d)


def ci_dict(values: dict[str, list[float]]) -> dict[str, float]:
    m, lo, hi = cluster_ci(values)
    n = sum(len(v) for v in values.values())
    return {"mean": m, "lo": lo, "hi": hi, "runs": n, "tasks": len(values)}


def kappa(a: list[bool], b: list[bool]) -> float:
    if not a:
        return float("nan")
    x, y = np.array(a, dtype=float), np.array(b, dtype=float)
    po = float((x == y).mean())
    pe = float(x.mean() * y.mean() + (1 - x.mean()) * (1 - y.mean()))
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


def confusion(runs: list[dict[str, Any]], reader: str, judge_s: str) -> dict[str, Any]:
    rows = [(vote(r, reader, judge_s), r["votes"]["exec_string"]["correct"], r) for r in runs]
    rows = [(a, b, r) for a, b, r in rows if a is not None]
    cells = Counter((a, b) for a, b, _ in rows)
    n = len(rows)
    looks_right_wrong = per_task([r for _, _, r in rows], lambda r: vote(r, reader, judge_s) and not r["votes"]["exec_string"]["correct"])
    looks_wrong_right = per_task([r for _, _, r in rows], lambda r: (not vote(r, reader, judge_s)) and r["votes"]["exec_string"]["correct"])
    read_pass = cells[(True, True)] + cells[(True, False)]
    read_fail = cells[(False, True)] + cells[(False, False)]
    return {
        "n": n,
        "both_pass": cells[(True, True)],
        "read_pass_exec_fail": cells[(True, False)],
        "read_fail_exec_pass": cells[(False, True)],
        "both_fail": cells[(False, False)],
        "share_read_pass_exec_fail": ci_dict(looks_right_wrong),
        "share_read_fail_exec_pass": ci_dict(looks_wrong_right),
        "of_read_pass_exec_fail": cells[(True, False)] / read_pass if read_pass else float("nan"),
        "of_read_fail_exec_pass": cells[(False, True)] / read_fail if read_fail else float("nan"),
        "agreement": (cells[(True, True)] + cells[(False, False)]) / n if n else float("nan"),
        "kappa": kappa([a for a, _, _ in rows], [b for _, b, _ in rows]),
    }


def trace_record(run: dict[str, Any], category: str, judge_s: str) -> dict[str, Any]:
    return {
        "category": category,
        "task": run["task"],
        "model": run["model"],
        "arm": run["arm"],
        "repeat": run["repeat"],
        "expected": run["expected"],
        "stated_line": run.get("stated_line", ""),
        "stated": run.get("stated", {}),
        "final_code": run.get("final_code", ""),
        "code_source": run.get("code_source"),
        "exec": run.get("exec"),
        "votes": {g: vote(run, g, judge_s) for g in (*READERS, "exec_string", "exec_tolerant")},
        "judge_reasoning": {k: v.get("reasoning", "") for k, v in run.get("judges", {}).get(judge_s, {}).items()},
        "steps": run.get("steps", []),
        "final_message": run.get("final_message", ""),
    }


def main() -> None:
    runs = load_runs()
    judges_seen = attach_judges(runs)
    main_judge = "haiku55" if "haiku55" in judges_seen else (next(iter(judges_seen)) if judges_seen else "")
    audit = json.loads(AUDIT.read_text()) if AUDIT.exists() else {"labels": []}
    out: dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "grader_labels": GRADER_LABELS,
        "arm_labels": ARM_LABELS,
        "model_labels": {SHORT.get(m, m): lab for m, lab in MODEL_LABELS.items()},
        "main_judge": main_judge,
        "judges": judges_seen,
        "dataset": _dataset(),
        "configs": [],
        "paired": [],
        "prices": {
            "source": PRICE_SOURCE,
            "usd_per_1m": {SHORT.get(m, m): p for m, p in PRICES_USD_PER_1M.items()},
        },
    }
    traces: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for (model_s, arm), rs in sorted(runs.items()):
        if not rs:
            continue
        k = max(r["repeat"] for r in rs) + 1
        cfg: dict[str, Any] = {
            "model": model_s,
            "arm": arm,
            "k": k,
            "tasks": len({r["task"] for r in rs}),
            "runs": len(rs),
            "agent_errors": sum(r.get("stop") == "error" for r in rs),
        }
        cfg["accuracy"] = {}
        for g in (*READERS, "exec_string", "exec_tolerant"):
            vals = per_task(rs, lambda r, g=g: vote(r, g, main_judge))
            if vals:
                cfg["accuracy"][g] = ci_dict(vals)
        cfg["confusion"] = {g: confusion(rs, g, main_judge) for g in READERS if any(vote(r, g, main_judge) is not None for r in rs)}
        # categories of disagreement against the official string match
        lr = Counter(classify_looks_right(r) for r in rs if r["votes"]["read_string"]["correct"] and not r["votes"]["exec_string"]["correct"])
        lw = Counter(classify_looks_wrong(r) for r in rs if not r["votes"]["read_string"]["correct"] and r["votes"]["exec_string"]["correct"])
        cfg["looks_right_categories"] = {c: lr.get(c, 0) for c in LOOKS_RIGHT}
        cfg["looks_wrong_categories"] = {c: lw.get(c, 0) for c in LOOKS_WRONG}
        cfg["exec_failures"] = dict(Counter(exec_failure(r) for r in rs if exec_failure(r)))
        # the agent's stated answer vs what its own script printed
        both = [r for r in rs if r["votes"]["read_string"]["found"] and r["votes"]["exec_string"]["found"]]
        cfg["stated_vs_printed"] = {
            "runs_with_both": len(both),
            "disagree_tolerant": sum(
                1
                for r in both
                if any(
                    not tolerant_equal(r["stated"].get(n), v)
                    for n, v in r["votes"]["exec_string"]["found"].items()
                )
            ),
        }
        # cost, latency, tool use
        costs = [r["cost_usd"] for r in rs]
        lat = [r["latency_ms"] / 1000 for r in rs]
        exec_correct = per_task(rs, lambda r: r["votes"]["exec_string"]["correct"])
        total_correct = sum(sum(v) for v in exec_correct.values())
        cfg["cost"] = {
            "agent_total_usd": float(sum(costs)),
            "per_task_usd": float(np.mean(costs)),
            "per_correct_usd": float(sum(costs) / total_correct) if total_correct else float("inf"),
            "judge_total_usd": float(
                sum(v.get("cost_usd", 0.0) for r in rs for j in r.get("judges", {}).values() for v in j.values())
            ),
        }
        cfg["latency_s"] = {"p50": percentile(lat, 50), "p95": percentile(lat, 95)}
        cfg["exec_wall_s"] = {
            "p50": percentile([r["exec"]["wall_ms"] / 1000 for r in rs if r.get("exec", {}).get("ran")], 50),
            "p95": percentile([r["exec"]["wall_ms"] / 1000 for r in rs if r.get("exec", {}).get("ran")], 95),
        }
        cfg["tool_calls_mean"] = float(np.mean([r.get("tool_calls", 0) for r in rs]))
        cfg["model_calls_mean"] = float(np.mean([r.get("model_calls", 0) for r in rs]))
        cfg["tokens_mean"] = {
            key: float(np.mean([r["usage"].get(key, 0) for r in rs]))
            for key in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
        }
        cfg["code_source"] = dict(Counter(r.get("code_source", "none") for r in rs))
        cfg["stop"] = dict(Counter(r.get("stop", "") for r in rs))
        cfg["by_level"] = {
            lvl: {g: ci_dict(per_task([r for r in rs if r.get("level") == lvl], lambda r, g=g: vote(r, g, main_judge)))["mean"]
                  for g in ("read_string", "judge_ref", "exec_string")}
            for lvl in ("easy", "medium", "hard")
        }
        # repeatability: share of tasks with the same exec verdict on all repeats
        same = [len(set(v)) == 1 for v in exec_correct.values() if len(v) == k]
        cfg["same_exec_verdict_all_repeats"] = float(np.mean(same)) if same else float("nan")
        cfg["exec_accuracy_per_repeat"] = [
            float(np.mean([r["votes"]["exec_string"]["correct"] for r in rs if r["repeat"] == i])) for i in range(k)
        ]
        out["configs"].append(cfg)
        # traces: up to 3 per category per config, first repeat first, deterministic order
        ordered = sorted(rs, key=lambda r: (r["repeat"], int(r["task"].split("-")[1])))
        for r in ordered:
            rp, ep = r["votes"]["read_string"]["correct"], r["votes"]["exec_string"]["correct"]
            if rp and not ep:
                cat = "looks_right__" + classify_looks_right(r)
            elif ep and not rp:
                cat = "looks_wrong__" + classify_looks_wrong(r)
            else:
                f = exec_failure(r)
                if not f:
                    continue
                cat = "exec_fail__" + f
            key = f"{cat}|{model_s}|{arm}"
            if len(traces[key]) < 3 and all(t["task"] != r["task"] for t in traces[key]):
                traces[key].append(trace_record(r, cat, main_judge))
    # paired comparisons on the same tasks
    for (model_s, _arm) in sorted(runs):
        if (model_s, "oneshot") in runs and (model_s, "revise") in runs and _arm == "oneshot":
            a, b = runs[(model_s, "revise")], runs[(model_s, "oneshot")]
            for g in (*READERS, "exec_string"):
                va = per_task(a, lambda r, g=g: vote(r, g, main_judge))
                vb = per_task(b, lambda r, g=g: vote(r, g, main_judge))
                if va and vb:
                    out["paired"].append({"model": model_s, "comparison": "revise minus oneshot", "grader": g, **paired_diff(va, vb)})
        for arm in ("oneshot", "revise"):
            if (model_s, arm) not in runs or _arm != arm:
                continue
            rs = runs[(model_s, arm)]
            ve = per_task(rs, lambda r: r["votes"]["exec_string"]["correct"])
            for g in READERS:
                vg = per_task(rs, lambda r, g=g: vote(r, g, main_judge))
                if vg:
                    out["paired"].append({"model": model_s, "arm": arm, "comparison": f"{g} minus exec_string", "grader": g, **paired_diff(vg, ve)})
    # audit
    out["audit"] = summarize_audit(audit, runs)
    # spend
    pilot = json.loads((RESULTS / "pilot.json").read_text()) if (RESULTS / "pilot.json").exists() else None
    out["pilot"] = pilot
    spend = {}
    for c in out["configs"]:
        spend[f"agent {c['model']}/{c['arm']}"] = c["cost"]["agent_total_usd"]
        spend[f"judges on {c['model']}/{c['arm']}"] = c["cost"]["judge_total_usd"]
    if pilot:
        spend["pilot"] = pilot.get("spent_usd", 0.0)
    extra = RESULTS / "extra_spend.json"
    if extra.exists():
        spend.update(json.loads(extra.read_text()))
    out["spend"] = {"items": spend, "total_usd": float(sum(spend.values()))}
    esc = RESULTS / "sandbox_escapes.json"
    if esc.exists():
        e = json.loads(esc.read_text())
        out["sandbox"] = {k: e[k] for k in ("summary", "rlimit_cpu_probe", "machine", "limits_benchmark", "limits_sandbox")}
    # write traces
    TRACES.mkdir(parents=True, exist_ok=True)
    for old in TRACES.glob("*.json"):
        old.unlink()
    index = []
    for _key, recs in sorted(traces.items()):
        for rec in recs:
            name = f"{rec['category']}__{SHORT.get(rec['model'], rec['model'])}__{rec['arm']}__{rec['task']}__r{rec['repeat']}.json"
            (TRACES / name).write_text(json.dumps(rec, indent=1) + "\n")
            index.append({"file": name, "category": rec["category"], "task": rec["task"], "arm": rec["arm"], "model": SHORT.get(rec["model"], rec["model"])})
    out["traces"] = index
    (RESULTS / "results.json").write_text(json.dumps(out, indent=1, default=float) + "\n")
    print(f"wrote {RESULTS / 'results.json'} ({len(out['configs'])} configs, {len(index)} traces)")


def _dataset() -> dict[str, Any]:
    from bench.download_data import COMMIT

    from dataexec.paths import CHECKSUMS
    from dataexec.tasks import load_tasks

    sums = json.loads(CHECKSUMS.read_text()) if CHECKSUMS.exists() else {}
    tasks = load_tasks()
    return {
        "name": "InfiAgent-DABench, validation split",
        "commit": COMMIT,
        "tasks": len(tasks),
        "tables": len({t.file_name for t in tasks}),
        "files_checksummed": len(sums.get("files", sums)),
        "licence": "Apache-2.0",
    }


def summarize_audit(audit: dict[str, Any], runs: dict[tuple[str, str], list[dict[str, Any]]]) -> dict[str, Any]:
    labels = audit.get("labels", [])
    if not labels:
        return {"n": 0}
    by_dir: dict[str, Counter] = defaultdict(Counter)
    cats: dict[str, Counter] = defaultdict(Counter)
    for lab in labels:
        by_dir[lab["direction"]][lab["truth"]] += 1
        cats[lab["direction"]][lab["category"]] += 1
    return {
        "n": len(labels),
        "method": audit.get("method", ""),
        "by_direction": {d: dict(c) for d, c in by_dir.items()},
        "categories": {d: dict(c) for d, c in cats.items()},
        "labels": labels,
    }


if __name__ == "__main__":
    main()
