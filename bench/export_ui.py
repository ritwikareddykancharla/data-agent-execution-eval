"""Write ui/data/ from bench/results/: results.json (with generated page text), cases.json (every run
of the first repeat plus every run where a reading grader and execution disagree, trimmed), escapes.json
and the architecture SVG."""

from __future__ import annotations

import json
import math
import shutil
from typing import Any

from bench.analyze import LOOKS_RIGHT, LOOKS_WRONG, attach_judges, load_runs
from bench.render_readme import _anon, abstract_paragraphs, method_html, sandbox_html

from dataexec.grading import extract_answers, score_answers
from dataexec.paths import RESULTS, ROOT, UI
from dataexec.tasks import load_tasks

OUT = UI / "data"
CODE_MAX, OUT_MAX, ERR_MAX, WHY_MAX, STEP_CODE, STEP_OUT = 5000, 1500, 700, 700, 2500, 700


def finite(x: Any) -> Any:
    """JSON for browsers: NaN and infinity become null."""
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: finite(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [finite(v) for v in x]
    return x


def trim(s: str | None, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[:n] + "\n...[cut]"


def case(run: dict[str, Any], judge_s: str, audit: dict[tuple, dict]) -> dict[str, Any]:
    j = run.get("judges", {}).get(judge_s, {})
    votes = run["votes"]
    expected = tuple(tuple(x) for x in run["expected"])
    printed = run["exec"].get("printed") or extract_answers(run["exec"]["stdout"])
    c = {
        "id": int(run["task"].split("-")[1]),
        "t": run["task"],
        "m": run["model_s"],
        "a": run["arm"],
        "r": run["repeat"],
        "v": {
            "rs": votes["read_string"]["correct"],
            "rt": votes["read_tolerant"]["correct"],
            "jr": (j.get("judge_ref") or {}).get("correct"),
            "jn": (j.get("judge_noref") or {}).get("correct"),
            "es": votes["exec_string"]["correct"],
            "et": votes["exec_tolerant"]["correct"],
        },
        "rc": run["exec"].get("exit_code"),
        "kb": run["exec"].get("killed_by"),
        "out": trim(run["exec"].get("stdout"), OUT_MAX),
        "err": trim(run["exec"].get("stderr_tail"), ERR_MAX),
        "code": trim(run.get("final_code"), CODE_MAX),
        "src": run.get("code_source"),
        "exp": [list(x) for x in expected],
        "sa": {k: v for k, v in run.get("stated", {}).items() if k in dict(expected)},
        "pr": {k: v for k, v in printed.items() if k in dict(expected)},
        "okS": score_answers(run.get("stated", {}), expected, "official").per_answer,
        "okP": score_answers(printed, expected, "official").per_answer,
        "stl": trim(run.get("stated_line"), 400),
        "jrw": trim((j.get("judge_ref") or {}).get("reasoning"), WHY_MAX),
        "jnw": trim((j.get("judge_noref") or {}).get("reasoning"), WHY_MAX),
        "tc": run.get("tool_calls", 0),
    }
    if run["arm"] == "revise":
        c["steps"] = [
            {
                "c": trim(s.get("code"), STEP_CODE),
                "o": trim(s.get("stdout") or s.get("stderr_tail"), STEP_OUT),
                "e": s.get("exit_code"),
                "k": s.get("killed_by"),
            }
            for s in run.get("steps", [])
            if s.get("type") == "tool"
        ]
    a = audit.get((run["model_s"], run["arm"], run["task"], run["repeat"]))
    if a:
        c["au"] = {"truth": a["truth"], "note": a["note"], "category": a["category"]}
    return c


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    res = json.loads((RESULTS / "results.json").read_text())
    runs = load_runs()
    attach_judges(runs)
    judge_s = res["main_judge"]
    audit = {
        (lab["model"], lab["arm"], lab["task"], lab["repeat"]): lab
        for lab in res.get("audit", {}).get("labels", [])
    }
    cases = []
    for (model_s, _arm), rs in sorted(runs.items()):
        for r in sorted(rs, key=lambda r: (int(r["task"].split("-")[1]), r["repeat"])):
            r["model_s"] = model_s
            c = case(r, judge_s, audit)
            disagree = any(
                c["v"][k] is not None and c["v"][k] != c["v"]["es"] for k in ("rs", "rt", "jr", "jn")
            )
            if r["repeat"] == 0 or disagree or "au" in c:
                cases.append(c)
    tasks = {
        t.key: {"q": t.question, "c": t.constraints, "f": t.format, "file": t.file_name, "lvl": t.level}
        for t in load_tasks()
    }
    (OUT / "cases.json").write_text(
        json.dumps(finite({"tasks": tasks, "cases": cases}), separators=(",", ":"), allow_nan=False)
    )

    esc = json.loads((RESULTS / "sandbox_escapes.json").read_text())
    by: dict[str, dict[str, Any]] = {}
    for r in esc["results"]:
        row = by.setdefault(
            r["id"], {"id": r["id"], "category": r["category"], "description": r["description"]}
        )
        tail = (r["stderr_tail"] or r["stdout_tail"] or "").strip().splitlines()
        how = _anon(r["killed_by"] and f"killed: {r['killed_by']}" or (tail[-1] if tail else "no effect"))
        row["sandbox" if r["runner"] == "sandbox" else "control"] = {
            "escaped": r["escaped"],
            "how": how if r["runner"] == "sandbox" else _anon(r["evidence"]),
        }
    (OUT / "escapes.json").write_text(
        json.dumps({"rows": list(by.values()), "summary": esc["summary"]}, indent=1)
    )

    ui = dict(res)
    ui.pop("traces", None)
    if "audit" in ui:
        ui["audit"] = {k: v for k, v in ui["audit"].items() if k != "labels"}
    ui["abstract"] = abstract_paragraphs(res)
    ui["ui_text"] = ui_text(res)
    (OUT / "results.json").write_text(json.dumps(finite(ui), indent=1, allow_nan=False))
    shutil.copyfile(ROOT / "doc" / "architecture.svg", OUT / "architecture.svg")
    size = sum(p.stat().st_size for p in OUT.iterdir())
    print(f"wrote {OUT} ({len(cases)} cases, {size / 1e6:.1f} MB)")


def ui_text(res: dict[str, Any]) -> dict[str, Any]:
    from bench.render_readme import accuracy_intro, audit_html, confusion_intro, disagree_intro

    return {
        "confusion_intro": confusion_intro(res),
        "accuracy_intro": accuracy_intro(res),
        "disagree_intro": disagree_intro(res),
        "looks_right_labels": LOOKS_RIGHT,
        "looks_wrong_labels": LOOKS_WRONG,
        "audit_html": audit_html(res),
        "sandbox_html": sandbox_html(res),
        "method_html": method_html(res),
    }


if __name__ == "__main__":
    main()
