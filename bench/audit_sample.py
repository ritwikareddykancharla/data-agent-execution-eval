"""Pick the disagreements to audit by hand and print each one compactly for reading.

Strata: for every configuration, runs where (a) the string match passes and execution fails, (b) the
string match fails and execution passes, (c) the judge with reference passes and execution fails,
(d) the judge with reference fails and execution passes. Up to PER_STRATUM runs per stratum and
configuration, one run per question, drawn with a fixed seed. The labels go in bench/audit/labels.json,
written by hand after reading the printout; this script never writes labels.

    uv run python -m bench.audit_sample > /tmp/audit.txt
"""

from __future__ import annotations

import json
import random
import sys

from bench.analyze import attach_judges, load_runs, vote

from dataexec.grading import extract_answers

PER_STRATUM = 3
SEED = 20261213
STRATA = {
    "string_pass_exec_fail": ("read_string", True),
    "string_fail_exec_pass": ("read_string", False),
    "judge_pass_exec_fail": ("judge_ref", True),
    "judge_fail_exec_pass": ("judge_ref", False),
}


def sample() -> list[tuple[str, dict]]:
    runs = load_runs()
    attach_judges(runs)
    picked: list[tuple[str, dict]] = []
    for (model_s, arm), rs in sorted(runs.items()):
        for stratum, (grader, reader_pass) in STRATA.items():
            rng = random.Random(f"{SEED}|{model_s}|{arm}|{stratum}")
            pool = [
                r
                for r in rs
                if vote(r, grader, "haiku55") is reader_pass
                and r["votes"]["exec_string"]["correct"] is (not reader_pass)
            ]
            pool.sort(key=lambda r: (r["task"], r["repeat"]))
            rng.shuffle(pool)
            seen: set[str] = set()
            n = 0
            for r in pool:
                if r["task"] in seen:
                    continue
                seen.add(r["task"])
                r["model_s"] = model_s
                picked.append((stratum, r))
                n += 1
                if n == PER_STRATUM:
                    break
    return picked


def show(stratum: str, r: dict) -> str:
    j = r.get("judges", {}).get("haiku55", {})
    out = [
        "=" * 100,
        f"{stratum} | {r['model_s']} {r['arm']} {r['task']} r{r['repeat']} | level {r.get('level')}",
        f"expected: {r['expected']}",
        f"stated line: {r.get('stated_line', '')!r}",
        f"printed: {extract_answers(r['exec']['stdout'])}  exit {r['exec'].get('exit_code')} killed {r['exec'].get('killed_by')}",
        f"votes: rs={r['votes']['read_string']['correct']} rt={r['votes']['read_tolerant']['correct']} "
        f"jr={(j.get('judge_ref') or {}).get('correct')} jn={(j.get('judge_noref') or {}).get('correct')} "
        f"es={r['votes']['exec_string']['correct']} et={r['votes']['exec_tolerant']['correct']}",
        f"judge_ref says: {(j.get('judge_ref') or {}).get('reasoning', '')}",
        "--- final script",
        (r.get("final_code") or "(none)")[:3000],
        "--- stdout (tail)",
        r["exec"]["stdout"][-800:],
        "--- stderr (tail)",
        (r["exec"].get("stderr_tail") or "")[-500:],
    ]
    if r["arm"] == "revise":
        tools = [s for s in r.get("steps", []) if s.get("type") == "tool"]
        out.append(
            f"--- agent sandbox runs: {len(tools)}; last stdout: {(tools[-1].get('stdout') or '')[-300:] if tools else ''!r}"
        )
    return "\n".join(out)


def main() -> None:
    picked = sample()
    print(f"{len(picked)} runs to audit", file=sys.stderr)
    for stratum, r in picked:
        print(show(stratum, r))
    keys = [
        {"stratum": s, "model": r["model_s"], "arm": r["arm"], "task": r["task"], "repeat": r["repeat"]}
        for s, r in picked
    ]
    print(json.dumps(keys), file=sys.stderr)


if __name__ == "__main__":
    main()
