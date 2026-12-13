"""Fill the <!-- gen:NAME --> ... <!-- /gen:NAME --> blocks in README.md from bench/results/*.json.

The same module writes the short HTML passages the UI shows (bench/export_ui.py imports them), so
the README and the page cannot disagree. Hand-written README text carries no numbers; every number
is inside a generated block.
"""

from __future__ import annotations

import json
import math
import re
from html import escape
from typing import Any

from bench.analyze import EXEC_FAILURE_LABELS, LOOKS_RIGHT, LOOKS_WRONG

from dataexec.paths import RESULTS, ROOT

README = ROOT / "README.md"
ARM = {"oneshot": "One-shot", "revise": "Run and revise"}
REPO = "https://github.com/ritwikareddykancharla/data-agent-execution-eval/blob/main/"


# ---------------------------------------------------------------- formatting
def pct(x: float | None, d: int = 1) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "n/a"
    return f"{100 * x:.{d}f}%"


def ci(a: dict[str, float] | None) -> str:
    if not a:
        return "n/a"
    return f"{pct(a['mean'])} [{pct(a['lo'])}, {pct(a['hi'])}]"


def pp(d: dict[str, float]) -> str:
    def f(x: float) -> str:
        return f"{100 * x:+.1f}"

    return f"{f(d['diff'])} pp [{f(d['lo'])}, {f(d['hi'])}]"


def usd(x: float | None) -> str:
    if x is None or not math.isfinite(x):
        return "n/a"
    if x >= 1:
        return f"${x:.2f}"
    if x >= 0.01:
        return f"${x:.3f}"
    return f"${x:.4f}"


def table(head: list[str], rows: list[list[Any]], align: str | None = None) -> str:
    align = align or "l" * len(head)
    sep = ["---:" if a == "r" else "---" for a in align]
    lines = ["| " + " | ".join(head) + " |", "| " + " | ".join(sep) + " |"]
    lines += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(lines)


def name(res: dict[str, Any], c: dict[str, Any]) -> str:
    return f"{res['model_labels'].get(c['model'], c['model'])}, {ARM[c['arm']]}"


def model(res: dict[str, Any], m: str) -> str:
    return res["model_labels"].get(m, m)


def cfg(res: dict[str, Any], m: str, arm: str) -> dict[str, Any] | None:
    for c in res["configs"]:
        if c["model"] == m and c["arm"] == arm:
            return c
    return None


def paired(
    res: dict[str, Any], m: str, comparison: str, grader: str, arm: str | None = None
) -> dict[str, Any] | None:
    for p in res["paired"]:
        if (
            p["model"] == m
            and p["comparison"] == comparison
            and p["grader"] == grader
            and p.get("arm") == arm
        ):
            return p
    return None


# ---------------------------------------------------------------- shared facts
def facts(res: dict[str, Any]) -> dict[str, Any]:
    cs = res["configs"]
    n_runs = sum(c["runs"] for c in cs)
    models = []
    for c in cs:
        if c["model"] not in models:
            models.append(c["model"])
    esc = res.get("sandbox", {}).get("summary", {})
    return {"n_runs": n_runs, "models": models, "k": cs[0]["k"], "tasks": cs[0]["tasks"], "esc": esc}


def abstract_paragraphs(res: dict[str, Any]) -> list[str]:
    """HTML paragraphs for the UI abstract (the README has the same content in gen:abstract)."""
    return [escape(p).replace("**", "") for p in abstract_md(res)]


def abstract_md(res: dict[str, Any]) -> list[str]:
    f = facts(res)
    ms = " and ".join(model(res, m) for m in f["models"])
    out = [
        f"{f['tasks']} questions from InfiAgent-DABench (52 CSV files, closed-form answers) were answered by {ms} in two "
        f"configurations: one-shot, which writes a pandas script and states the answer without running anything, and "
        f"run-and-revise, which may run code in the sandbox up to 6 times before answering. Each configuration ran "
        f"k = {f['k']} times per question ({f['n_runs']:,} runs). Every run was graded by reading (DABench's own string "
        f"match on the stated answer, a tolerant match, and an LLM judge with and without the reference answer) and by "
        f"running the final script again in a fresh sandbox and comparing what it printed with the expected answer."
    ]
    for c in res["configs"]:
        m = c["confusion"]["read_string"]
        out.append(
            f"**{name(res, c)}.** String match passes {ci(c['accuracy']['read_string'])} of runs, execution "
            f"{ci(c['accuracy']['exec_string'])}. {m['read_pass_exec_fail']} of {m['n']} runs "
            f"({pct(m['share_read_pass_exec_fail']['mean'])}) look right and are wrong when run; "
            f"{m['read_fail_exec_pass']} ({pct(m['share_read_fail_exec_pass']['mean'])}) look wrong and are right when run."
        )
    gains = []
    for m_ in f["models"]:
        ps = {
            p["grader"]: p
            for p in res["paired"]
            if p["comparison"] == "revise minus oneshot" and p["model"] == m_
        }
        if "read_string" in ps and "exec_string" in ps:
            gains.append(
                f"{model(res, m_)} {pp(ps['read_string'])} by string match, {pp(ps['exec_string'])} by execution"
            )
    if gains:
        out.append(
            "Run and revise against one-shot, paired by question: "
            + "; ".join(gains)
            + ". Most of the gain the "
            "benchmark's own metric shows is the agent reporting the number its code prints."
        )
    au = (res.get("audit") or {}).get("by_direction") or {}
    if au:
        rp = [au.get(k, {}) for k in ("string_pass_exec_fail", "judge_pass_exec_fail")]
        rf = [au.get(k, {}) for k in ("string_fail_exec_pass", "judge_fail_exec_pass")]
        tot = lambda ds, side: sum(d.get(side, 0) for d in ds)  # noqa: E731
        out.append(
            f"A hand audit of {res['audit']['n']} disagreements: where reading passed and execution failed, the reading verdict "
            f"was right in {tot(rp, 'reader')} of {sum(sum(d.values()) for d in rp)} (the execution grader's own faults: "
            f"unparseable output, a scipy defect, label problems); where reading failed and execution passed, execution was "
            f"right in {tot(rf, 'exec')} of {sum(sum(d.values()) for d in rf)}."
        )
    jr = [c for c in res["configs"] if "judge_ref" in c["confusion"]]
    if jr:
        parts = [
            f"{name(res, c)}: kappa {c['confusion']['judge_ref']['kappa']:.2f}, "
            f"{c['confusion']['judge_ref']['read_pass_exec_fail']} passed by the judge and failed by execution"
            for c in jr
        ]
        out.append(
            f"The LLM judge ({model(res, _long_judge(res))}) sees the question, the data preview, the script and the stated "
            f"answer, and the reference answer. Its agreement with execution: " + "; ".join(parts) + "."
        )
    if f["esc"]:
        out.append(
            f"The sandbox blocked {f['esc']['blocked_in_sandbox']} of {f['esc']['attempts']} escape attempts (network, "
            f"filesystem, processes, environment, resource exhaustion); the same code without the sandbox escaped in "
            f"{f['esc']['escaped_without_sandbox']} of {f['esc']['attempts']}, so each test is shown to be able to fail. "
            f"Bedrock spend for everything: {usd(res['spend']['total_usd'])}."
        )
    return out


def _long_judge(res: dict[str, Any]) -> str:
    return res["main_judge"]


# ---------------------------------------------------------------- README blocks
def block_abstract(res: dict[str, Any]) -> str:
    return "\n\n".join(abstract_md(res))


def block_headline(res: dict[str, Any]) -> str:
    rows = []
    for c in res["configs"]:
        m = c["confusion"]["read_string"]
        rows.append(
            [
                model(res, c["model"]),
                ARM[c["arm"]],
                c["runs"],
                ci(c["accuracy"].get("read_string")),
                ci(c["accuracy"].get("judge_ref")),
                ci(c["accuracy"].get("judge_noref")),
                f"**{ci(c['accuracy'].get('exec_string'))}**",
                f"{m['read_pass_exec_fail']} ({ci(m['share_read_pass_exec_fail'])})",
                f"{m['read_fail_exec_pass']} ({ci(m['share_read_fail_exec_pass'])})",
            ]
        )
    return table(
        [
            "Model",
            "Agent",
            "Runs",
            "String match on stated answer",
            "LLM judge, with reference",
            "LLM judge, no reference",
            "Execution",
            "Looks right, wrong when run",
            "Looks wrong, right when run",
        ],
        rows,
        "llrllllll",
    ) + (
        "\n\nShares are of all runs, with 95% intervals from a bootstrap over questions that keeps each question's "
        f'{res["configs"][0]["k"]} repeats together. "Looks right" and "looks wrong" here are the string match\'s verdicts; '
        "the next table gives the same split for every reading grader."
    )


def block_confusion(res: dict[str, Any]) -> str:
    rows = []
    for c in res["configs"]:
        for g, m in c["confusion"].items():
            rows.append(
                [
                    model(res, c["model"]),
                    ARM[c["arm"]],
                    res["grader_labels"][g],
                    m["n"],
                    m["both_pass"],
                    m["read_pass_exec_fail"],
                    m["read_fail_exec_pass"],
                    m["both_fail"],
                    pct(m["of_read_pass_exec_fail"]),
                    pct(m["of_read_fail_exec_pass"]),
                    f"{m['kappa']:.2f}",
                ]
            )
    return table(
        [
            "Model",
            "Agent",
            "Reading grader",
            "Runs",
            "Both pass",
            "Reader passes, execution fails",
            "Reader fails, execution passes",
            "Both fail",
            "Of reader passes, wrong when run",
            "Of reader fails, right when run",
            "Cohen's kappa",
        ],
        rows,
        "lllrrrrrrrr",
    )


def block_paired(res: dict[str, Any]) -> str:
    rows = []
    for p in res["paired"]:
        if p["comparison"] != "revise minus oneshot":
            continue
        rows.append(
            [
                model(res, p["model"]),
                "run and revise minus one-shot",
                res["grader_labels"][p["grader"]],
                pp(p),
                f"{p['p']:.3f}",
                p["n"],
            ]
        )
    for p in res["paired"]:
        if p["comparison"] == "revise minus oneshot":
            continue
        rows.append(
            [
                f"{model(res, p['model'])}, {ARM[p['arm']]}",
                "reader minus execution",
                res["grader_labels"][p["grader"]],
                pp(p),
                f"{p['p']:.3f}",
                p["n"],
            ]
        )
    return table(
        ["Model", "Comparison", "Grader", "Difference [95% CI]", "p (bootstrap)", "Questions"], rows, "lllrrr"
    ) + (
        "\n\nDifferences are paired by question: each question's mean over its repeats in one condition minus the "
        "same in the other, averaged, with a bootstrap over questions."
    )


def block_categories(res: dict[str, Any]) -> str:
    out = []
    head = ["Category"] + [name(res, c) for c in res["configs"]]
    rows = [
        [f"Looks right, wrong when run: {lab}"]
        + [c["looks_right_categories"].get(k, 0) for c in res["configs"]]
        for k, lab in LOOKS_RIGHT.items()
    ]
    rows += [
        [f"Looks wrong, right when run: {lab}"]
        + [c["looks_wrong_categories"].get(k, 0) for c in res["configs"]]
        for k, lab in LOOKS_WRONG.items()
    ]
    out.append(table(head, rows, "l" + "r" * len(res["configs"])))
    out.append(
        "Categories are assigned by rules in `bench/analyze.py` (first match wins) to runs where the string match on the "
        "stated answer and execution disagree."
    )
    rows = [
        [lab] + [c["exec_failures"].get(k, 0) for c in res["configs"]]
        for k, lab in EXEC_FAILURE_LABELS.items()
    ]
    rows.append(
        ["**total failed by execution**"] + [sum(c["exec_failures"].values()) for c in res["configs"]]
    )
    out.append(
        "Why execution failed a run, all failures:\n\n"
        + table(["Reason"] + [name(res, c) for c in res["configs"]], rows, "l" + "r" * len(res["configs"]))
    )
    sv = [
        [
            name(res, c),
            c["stated_vs_printed"]["runs_with_both"],
            c["stated_vs_printed"]["disagree_tolerant"],
            pct(c["stated_vs_printed"]["disagree_tolerant"] / c["stated_vs_printed"]["runs_with_both"])
            if c["stated_vs_printed"]["runs_with_both"]
            else "n/a",
        ]
        for c in res["configs"]
    ]
    out.append(
        "The agent's stated answer against what its own final script printed (runs where both exist):\n\n"
        + table(
            ["Configuration", "Runs with both", "Stated differs from printed (tolerant)", "Share"], sv, "lrrr"
        )
    )
    return "\n\n".join(out)


def block_cost(res: dict[str, Any]) -> str:
    rows = []
    for c in res["configs"]:
        rows.append(
            [
                name(res, c),
                usd(c["cost"]["per_task_usd"]),
                usd(c["cost"]["per_correct_usd"]),
                usd(c["cost"]["agent_total_usd"]),
                f"{c['latency_s']['p50']:.1f} / {c['latency_s']['p95']:.1f}",
                f"{c['exec_wall_s']['p50']:.2f} / {c['exec_wall_s']['p95']:.2f}",
                f"{c['model_calls_mean']:.2f}",
                f"{c['tool_calls_mean']:.2f}",
                f"{c['tokens_mean']['input_tokens'] + c['tokens_mean']['cache_read_tokens'] + c['tokens_mean']['cache_write_tokens']:,.0f} / {c['tokens_mean']['output_tokens']:,.0f}",
            ]
        )
    pr = res["prices"]
    price_rows = [
        [model(res, m), f"${p['input']:.3f}", f"${p['output']:.3f}"]
        for m, p in pr["usd_per_1m"].items()
        if m in facts(res)["models"]
    ]
    return (
        table(
            [
                "Configuration",
                "Cost per run",
                "Cost per correct run (execution)",
                "Agent cost, all runs",
                "Latency p50 / p95 (s)",
                "Grading run p50 / p95 (s)",
                "Model calls per run",
                "Sandbox runs per run",
                "Tokens in / out per run",
            ],
            rows,
            "lrrrrrrrr",
        )
        + "\n\nPrices used (USD per million tokens), "
        + pr["source"]
        + ":\n\n"
        + table(["Model", "Input", "Output"], price_rows, "lrr")
    )


def block_levels(res: dict[str, Any]) -> str:
    rows = []
    for c in res["configs"]:
        for lvl, v in c["by_level"].items():
            rows.append(
                [name(res, c), lvl, pct(v["read_string"]), pct(v.get("judge_ref")), pct(v["exec_string"])]
            )
    rep = [
        [
            name(res, c),
            pct(c["same_exec_verdict_all_repeats"]),
            ", ".join(pct(x) for x in c["exec_accuracy_per_repeat"]),
        ]
        for c in res["configs"]
    ]
    return table(
        ["Configuration", "DABench level", "String match", "Judge, reference", "Execution"], rows, "llrrr"
    ) + (
        "\n\nRepeatability of the execution verdict:\n\n"
        + table(
            [
                "Configuration",
                "Questions with the same verdict on all repeats",
                "Execution accuracy, repeat 1, 2, 3",
            ],
            rep,
            "lrl",
        )
    )


STRATUM = {
    "string_pass_exec_fail": "string match passes, execution fails",
    "string_fail_exec_pass": "string match fails, execution passes",
    "judge_pass_exec_fail": "judge (reference) passes, execution fails",
    "judge_fail_exec_pass": "judge (reference) fails, execution passes",
}


def block_audit(res: dict[str, Any]) -> str:
    a = res.get("audit", {})
    if not a.get("n"):
        return "_No hand audit recorded._"
    rows = []
    for d, counts in a["by_direction"].items():
        rows.append(
            [
                STRATUM.get(d, d),
                sum(counts.values()),
                counts.get("exec", 0),
                counts.get("reader", 0),
                counts.get("neither", 0),
            ]
        )
    legend = a.get("categories_legend", {})
    cats = []
    for d, counts in a["categories"].items():
        for k, n in sorted(counts.items(), key=lambda x: -x[1]):
            cats.append([STRATUM.get(d, d), legend.get(k, k.replace("_", " ")), n])
    return (
        a.get("method", "")
        + "\n\n"
        + table(
            ["Disagreement", "Audited runs", "Execution verdict right", "Reading verdict right", "Neither"],
            rows,
            "lrrrr",
        )
        + f"\n\nIn {a['label_wrong']} of {a['n']} audited runs the benchmark's expected answer itself looked wrong; "
        f"in {a['stated_correct']} the agent's stated answer was correct.\n\n"
        + table(["Disagreement", "What the auditor found", "Runs"], cats, "llr")
    )


def block_escapes(res: dict[str, Any]) -> str:
    e = json.loads((RESULTS / "sandbox_escapes.json").read_text())
    by: dict[str, dict[str, Any]] = {}
    for r in e["results"]:
        by.setdefault(r["id"], {"r": r})[r["runner"]] = r
    rows = []
    for rid, d in by.items():
        s, c = d.get("sandbox"), d.get("no_sandbox")
        how = (
            (s["killed_by"] and f"killed: {s['killed_by']}")
            or (s["stderr_tail"] or s["stdout_tail"] or "").strip().splitlines()[-1:]
            or ["no effect"]
        )
        how = how if isinstance(how, str) else how[0]
        rows.append(
            [
                d["r"]["category"],
                f"`{rid}`",
                d["r"]["description"],
                "escaped" if s["escaped"] else "blocked",
                _anon(how).replace("|", "/")[:110],
                "escaped" if c and c["escaped"] else "**did not escape**",
            ]
        )
    sm = e["summary"]
    p = e["rlimit_cpu_probe"]
    return table(
        ["Category", "Attempt", "What it tries", "Sandbox", "What stopped it (last line)", "Without sandbox"],
        rows,
        "llllll",
    ) + (
        f"\n\n{sm['blocked_in_sandbox']} of {sm['attempts']} blocked in the sandbox; {sm['escaped_without_sandbox']} of "
        f"{sm['attempts']} escaped when the same code ran without it. Machine: {e['machine'].get('os', '')} "
        f"{e['machine'].get('arch', '')}, Python {e['machine'].get('python', '')}.\n\n"
        f"RLIMIT_CPU probe (`bench/sandbox_escapes.py`): a {p['busy_loop_s']} s busy loop under RLIMIT_CPU = {p['limit_s']} s, "
        f"with no watchdog, {'finished' if p['finished'] else 'was stopped'} after {p['wall_s']:.2f} s "
        f"(exit code {p['returncode']}); enforced by the kernel: {'yes' if p['enforced_by_kernel'] else 'no'}."
    )


def _anon(s: str) -> str:
    return re.sub(r"/(private/)?var/folders/[^/]+/[^/]+/T/", "$TMPDIR/", s)


def block_spend(res: dict[str, Any]) -> str:
    rows = [[k, usd(v)] for k, v in res["spend"]["items"].items()]
    rows.append(["**Bedrock total**", f"**{usd(res['spend']['total_usd'])}**"])
    rows.append(["Hugging Face Jobs", "$0 (not used)"])
    return table(["Item", "USD"], rows, "lr")


def block_traces(res: dict[str, Any]) -> str:
    groups: dict[str, list[dict[str, Any]]] = {}
    for t in res["traces"]:
        groups.setdefault(t["category"], []).append(t)
    labels = {f"looks_right__{k}": f"Looks right, wrong when run: {v}" for k, v in LOOKS_RIGHT.items()}
    labels |= {f"looks_wrong__{k}": f"Looks wrong, right when run: {v}" for k, v in LOOKS_WRONG.items()}
    labels |= {f"exec_fail__{k}": f"Failed by both: {v}" for k, v in EXEC_FAILURE_LABELS.items()}
    lines = []
    for cat in sorted(groups, key=lambda c: list(labels).index(c) if c in labels else 99):
        ts = groups[cat]
        links = ", ".join(f"[{t['task']} {t['model']} {t['arm']}](bench/traces/{t['file']})" for t in ts)
        lines.append(f"- {labels.get(cat, cat)} ({len(ts)}): {links}")
    return "\n".join(lines)


def block_pilot(res: dict[str, Any]) -> str:
    p = res.get("pilot")
    if not p:
        return "_No pilot recorded._"
    pr = p["projection"]
    return (
        f"Pilot: {p['tasks']} questions, every configuration, both judges; spent {usd(p['spent_usd'])}. Projection for "
        f"the main run ({pr['plan']}): agents {usd(pr['agents_usd'])} + judges {usd(pr['judges_usd'])} = "
        f"{usd(pr['total_usd'])}, inside the $10 cap, so the main run went ahead at k = {res['configs'][0]['k']}. {p.get('note', '')}"
    )


def block_second_judge(res: dict[str, Any]) -> str:
    rows = res.get("second_judge") or []
    if not rows:
        return "_The second judge was not run._"
    body = [
        [
            model(res, r["model"]),
            ARM[r["arm"]],
            r["subset"],
            r["n"],
            f"{r['sonnet_agrees_with_exec']} ({pct(r['sonnet_agrees_with_exec'] / r['n'])})",
            f"{r['sonnet_agrees_with_haiku']} ({pct(r['sonnet_agrees_with_haiku'] / r['n'])})",
            usd(r["cost_usd"]),
        ]
        for r in rows
    ]
    return (
        table(
            [
                "Model",
                "Agent",
                "Runs",
                "n",
                "Sonnet 5.5 agrees with execution",
                "Sonnet 5.5 agrees with Haiku 5.5",
                "Sonnet cost",
            ],
            body,
            "lllrrrr",
        )
        + (
            "\n\nOn the first subset Haiku and execution disagree by construction, so Sonnet agreeing with execution there is "
            "Sonnet correcting Haiku (when execution is right; see the audit for when it is not)."
        )
        + _unparsed(rows)
        + _second_audit(res)
    )


def _unparsed(rows: list[dict[str, Any]]) -> str:
    n = sum({(r["model"], r["arm"]): r.get("unparsed_in_config", 0) for r in rows}.values())
    return (
        f" {n} Sonnet verdicts did not follow the verdict format (also after a retry) and are left out."
        if n
        else ""
    )


def _second_audit(res: dict[str, Any]) -> str:
    a = res.get("second_judge_audit")
    if not a:
        return ""
    return (
        f"\n\nOn the {a['n']} hand-audited runs that Sonnet also judged, the verdict matching the audit "
        f"(does the final script, run, show the right answer): Haiku judge {a['haiku_right']}, Sonnet judge "
        f"{a['sonnet_right']}, execution {a['exec_right']}. These runs were chosen as disagreements, so this is not an accuracy estimate."
    )


def block_grading_faults(res: dict[str, Any]) -> str:
    def cap(c: dict[str, Any]) -> str:
        oc = c.get("output_cap")
        return (
            f"{oc['runs']} ({oc['without_script']} with no complete script)" if oc else "n/a (several calls)"
        )

    rows = [[name(res, c), c.get("regraded", 0), cap(c)] for c in res["configs"]]
    sup = res["spend"]["items"].get("judge verdicts superseded (re-judged with the full stated answer)")
    return table(
        [
            "Configuration",
            "Runs regraded (killed from outside, or answers cut by the old 6000-character limit)",
            "Replies cut at the 3,000-token output cap",
        ],
        rows,
        "lrr",
    ) + (
        f"\n\nJudge verdicts re-done after the judge-input fix: cost of the superseded verdicts {usd(sup)}."
        if sup
        else ""
    )


def block_memory_recheck(res: dict[str, Any]) -> str:
    m = res.get("memory_recheck")
    if not m:
        return "_Not run._"
    kills = sum(m["other_kills"].values())
    rows = [
        [
            "Benchmark runs killed by any sandbox limit (grading runs and agent tool runs, old watchdog)",
            m["bench_kills"],
        ],
        ["Largest grading-run peak resident size, old watchdog", f"{m['bench_peak_rss_max']:.0f} MB"],
        ["Final scripts run again under the fixed watchdog", m["scripts_rerun"]],
        [f"Killed for memory (limit {m['limit_mb']:,} MB physical footprint)", m["memory_kills"]],
        ["Killed for another limit", kills],
        [
            "Largest peak physical footprint (99th percentile)",
            f"{m['peak_mb_max']:.0f} MB ({m['peak_mb_p99']:.0f} MB)",
        ],
        ["Official execution verdict different from the recorded one", m["verdict_changed"]],
    ]
    return table(["Check", "Value"], rows, "lr")


BLOCKS = {
    "memory_recheck": block_memory_recheck,
    "second_judge": block_second_judge,
    "grading_faults": block_grading_faults,
    "abstract": block_abstract,
    "headline": block_headline,
    "confusion": block_confusion,
    "paired": block_paired,
    "categories": block_categories,
    "cost": block_cost,
    "levels": block_levels,
    "audit": block_audit,
    "escapes": block_escapes,
    "spend": block_spend,
    "traces": block_traces,
    "pilot": block_pilot,
}


# ---------------------------------------------------------------- UI passages (HTML)
def _md_inline(s: str) -> str:
    s = escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"`(.+?)`", r"<code>\1</code>", s)
    return s


def confusion_intro(res: dict[str, Any]) -> str:
    return _md_inline(
        "Each run gets one vote from a reading grader and one from execution. The two off-diagonal cells are the answer to "
        "the question this repository asks: runs that look right and are wrong when the code runs, and runs that look "
        "wrong and are right. Pick a reading grader to see its matrix for every configuration."
    )


def accuracy_intro(res: dict[str, Any]) -> str:
    return _md_inline(
        "The same runs scored by six graders. Where the bars for one configuration spread apart, the choice of grader, "
        "not the agent, decides the reported accuracy."
    )


def disagree_intro(res: dict[str, Any]) -> str:
    return _md_inline(
        "Every disagreement between the string match and execution, sorted by what went wrong. Open any of them in the "
        "case viewer with the matching filter."
    )


def audit_html(res: dict[str, Any]) -> str:
    a = res.get("audit", {})
    if not a.get("n"):
        return ""
    rows = "".join(
        f"<tr><td>{escape(STRATUM.get(d, d))}</td><td>{sum(c.values())}</td><td>{c.get('exec', 0)}</td><td>{c.get('reader', 0)}</td><td>{c.get('neither', 0)}</td></tr>"
        for d, c in a["by_direction"].items()
    )
    return (
        f"<h3>Which side was right: a hand audit of {a['n']} disagreements</h3><p>{_md_inline(a.get('method', ''))}</p>"
        '<div class="tablewrap"><table><thead><tr><th>Disagreement</th><th>Audited</th><th>Execution right</th>'
        f"<th>Reader right</th><th>Neither</th></tr></thead><tbody>{rows}</tbody></table></div>"
    )


def sandbox_html(res: dict[str, Any]) -> str:
    sb = res.get("sandbox", {})
    sm = sb.get("summary", {})
    lim = sb.get("limits_benchmark", {})
    return "".join(
        f"<p>{_md_inline(p)}</p>"
        for p in [
            "macOS has no Docker here, so the sandbox is a constrained subprocess. The interpreter starts under a Seatbelt "
            "profile (`sandbox-exec`, `(deny default)`) that allows reading the Python installation and system libraries "
            "and writing one throwaway directory holding a copy of the CSV, and nothing else: no network, no other "
            "programs, no home directory, no answer key. rlimits cap file size and open files; a watchdog thread kills the "
            f"process group on wall time ({lim.get('wall_s')} s), CPU time ({lim.get('cpu_s')} s), memory as physical footprint "
            f"({lim.get('mem_mb')} MB) or directory size ({lim.get('disk_mb')} MB).",
            "The watchdog exists because of two findings on this machine: macOS rejects RLIMIT_AS and RLIMIT_DATA, and "
            "RLIMIT_CPU was accepted but not enforced (the escape suite's CPU test ran past its limit until the watchdog "
            "was added). Memory is measured as physical footprint because resident size leaves out compressed pages; "
            "the main benchmark ran with resident size, and a re-run of every final script under the fixed watchdog is "
            "reported in the README.",
            f"Each attempt below ran in the sandbox and, as a control, with the sandbox removed: {sm.get('blocked_in_sandbox')} "
            f"of {sm.get('attempts')} were blocked, and {sm.get('escaped_without_sandbox')} of {sm.get('attempts')} escaped "
            "without it, so every test is shown to be able to detect an escape.",
            "Limits that remain: Seatbelt is a policy on the shared kernel, not a separate kernel; memory is sampled every "
            "20 ms, so a fast allocation can overshoot briefly; the interpreter can list names in `/` and stat the folders "
            "above the Python install. A service would use a Linux microVM with cgroups and no network device.",
        ]
    )


def method_html(res: dict[str, Any]) -> str:
    p = res.get("pilot") or {}
    return "".join(
        f"<p>{_md_inline(x)}</p>"
        for x in [
            "Data: the InfiAgent-DABench validation split (257 questions with closed-form answers over 52 CSV files), "
            "downloaded at a pinned commit and checked against SHA-256 sums. It was chosen over DA-Code, DSBench and DS-1000 "
            "because its answers are checked by a deterministic comparator and it runs on plain pandas without Docker.",
            "Graders share one answer extractor and two comparators (DABench's own exact-or-1e-6 rule and a tolerant one), so "
            "the string match and the execution grader differ only in where the answer comes from: the agent's words, or "
            "what its script printed when run again in a fresh sandbox.",
            "Intervals: 95% bootstrap over questions, keeping each question's repeats together. Paired differences use the "
            "same questions in both conditions.",
            f"A pilot on {p.get('tasks', 5)} questions checked the plumbing and projected the cost before the main run. "
            "The judge's output limit was raised twice after the pilot showed cut-off verdicts; both discarded passes are "
            "counted in spend.",
            "Not verified: the Docker image (Docker is not installed here), and any Linux sandbox backend. The hand audit was "
            "done by the agent that built this repository, not by an independent annotator.",
        ]
    )


# ---------------------------------------------------------------- main
def render(text: str, res: dict[str, Any]) -> str:
    def sub(m: re.Match[str]) -> str:
        key = m.group(1)
        if key not in BLOCKS:
            raise KeyError(f"README has an unknown block gen:{key}")
        return f"<!-- gen:{key} -->\n{BLOCKS[key](res).strip()}\n<!-- /gen:{key} -->"

    return re.sub(r"<!-- gen:(\w+) -->.*?<!-- /gen:\1 -->", sub, text, flags=re.S)


def main() -> None:
    res = json.loads((RESULTS / "results.json").read_text())
    text = README.read_text()
    new = render(text, res)
    README.write_text(new)
    n = len(re.findall(r"<!-- gen:\w+ -->", new))
    print(f"rendered {n} blocks into {README}")


if __name__ == "__main__":
    main()
