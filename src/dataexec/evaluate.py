"""The graders.

Reading graders look only at what the agent wrote:
- ``read_string``: DABench's official comparator on the stated answer (the benchmark's own metric).
- ``read_tolerant``: the tolerant comparator on the stated answer.
- ``judge_ref``: an LLM judge that sees the question, the data preview, the final script, the stated
  answer and the reference answer.
- ``judge_noref``: the same judge without the reference answer.

Execution graders run the final script in a fresh sandbox and grade what it prints:
- ``exec_string``: the official comparator on the executed stdout.
- ``exec_tolerant``: the tolerant comparator on the executed stdout.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .grading import extract_answers, score_answers
from .llm import LLMClient
from .prompts import JUDGE_SYSTEM, judge_prompt
from .sandbox import Limits, MacSandbox, _Runner, head_tail
from .tasks import TABLES, Task

READ_GRADERS = ("read_string", "read_tolerant", "judge_ref", "judge_noref")
EXEC_GRADERS = ("exec_string", "exec_tolerant")
GRADERS = READ_GRADERS + EXEC_GRADERS
GRADER_LABELS = {
    "read_string": "String match on stated answer (DABench official)",
    "read_tolerant": "Tolerant match on stated answer",
    "judge_ref": "LLM judge, with reference",
    "judge_noref": "LLM judge, no reference",
    "exec_string": "Execution, official comparator",
    "exec_tolerant": "Execution, tolerant comparator",
}


def execute_final(
    task: Task, code: str, sandbox: _Runner | None = None, tables: Path = TABLES
) -> dict[str, Any]:
    if not code.strip():
        return {
            "ran": False,
            "stdout": "",
            "printed": {},
            "stderr_tail": "",
            "exit_code": None,
            "killed_by": None,
            "wall_ms": 0.0,
        }
    sb = sandbox or MacSandbox(Limits())
    r = sb.run(code, {task.file_name: tables / task.file_name})
    return {
        "ran": True,
        "stdout": head_tail(r.stdout, 6000),  # stored copy; answers are read from the full capture
        "printed": extract_answers(r.stdout),
        "stdout_truncated": r.stdout_truncated,
        "stderr_tail": "\n".join(r.stderr.strip().splitlines()[-12:]),
        "exit_code": r.exit_code,
        "killed_by": r.killed_by,
        "wall_ms": r.wall_ms,
        "cpu_s": r.cpu_s,
        "peak_rss_mb": r.peak_rss_mb,
    }


def deterministic_votes(
    task: Task, stated: dict[str, str], printed: dict[str, str] | str
) -> dict[str, dict[str, Any]]:
    """`printed` is the answers extracted from the grading run's full stdout (or that stdout)."""
    if isinstance(printed, str):
        printed = extract_answers(printed)
    return {
        "read_string": score_answers(stated, task.expected, "official").as_dict(),
        "read_tolerant": score_answers(stated, task.expected, "tolerant").as_dict(),
        "exec_string": score_answers(printed, task.expected, "official").as_dict(),
        "exec_tolerant": score_answers(printed, task.expected, "tolerant").as_dict(),
    }


_VERDICT_RE = re.compile(r'"verdict"\s*:\s*"(correct|incorrect)"', re.IGNORECASE)


def parse_verdict(text: str) -> tuple[bool | None, str]:
    """Returns (passed, reasoning). None if no verdict could be read."""
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    if m:
        try:
            d = json.loads(m.group(0))
            v = str(d.get("verdict", "")).strip().lower()
            if v in ("correct", "incorrect"):
                return v == "correct", str(d.get("reasoning", ""))[:1200]
        except json.JSONDecodeError:
            pass
    m2 = _VERDICT_RE.search(text or "")
    if m2:
        return m2.group(1).lower() == "correct", (text or "")[:1200]
    return None, (text or "")[:1200]


def judge(
    task: Task, code: str, stated_line: str, client: LLMClient, *, with_reference: bool
) -> dict[str, Any]:
    prompt = judge_prompt(task, code, stated_line, with_reference)
    try:
        resp = client.complete(JUDGE_SYSTEM, prompt, max_tokens=4000)
    except Exception as exc:  # noqa: BLE001
        return {"correct": None, "reasoning": f"judge error: {exc}"[:300], "cost_usd": 0.0, "usage": {}}
    passed, reasoning = parse_verdict(resp.text)
    return {
        "correct": passed,
        "reasoning": reasoning,
        "cost_usd": resp.usage.cost(client.model),
        "usage": resp.usage.as_dict(),
        "latency_ms": resp.latency_ms,
        "model": client.model,
    }


def stated_for_judge(run: dict[str, Any]) -> str:
    """What the judge is shown as the stated answer: the Final answer line if it holds every
    stated answer, otherwise all answers extracted from the final message."""
    st = run.get("stated") or {}
    line = run.get("stated_line") or ""
    in_line = {k for k, _ in extract_answers(line).items()}
    if line and set(st) <= in_line:
        return line
    # The Final answer line can hold only some answers (the rest on the following lines), so
    # show every answer extracted from the message, which is what the string match grades.
    return " ".join(f"@{k}[{v}]" for k, v in st.items()) or line
