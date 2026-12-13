"""The two agent configurations.

``oneshot``: one model call. The model sees the question and the first rows of the table, writes a
script and states the answer without running anything.

``revise``: a tool loop written by hand (about 60 lines, so every step is recorded exactly). The
model may call ``run_python`` up to ``max_runs`` times; each call runs in a fresh sandbox. Then it
replies with a final script and a stated answer.

Both return an ``AgentRun``: the full step record, the final script, the stated answer, tokens,
cost and latency. Grading happens elsewhere (``evaluate.py``).
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .grading import code_blocks, extract_answers, prose
from .llm import LLMClient, Usage
from .prompts import OUT_OF_RUNS, RUN_PYTHON_TOOL, agent_system, task_message
from .sandbox import ExecResult, Limits, MacSandbox, _Runner
from .tasks import TABLES, Task

ARMS = ("oneshot", "revise")
TOOL_STDOUT_CHARS = 4000
FINAL_RE = re.compile(r"^\s*\**\s*final answer\s*\**\s*:?(.*)$", re.IGNORECASE | re.MULTILINE)


@dataclass
class AgentRun:
    arm: str
    model: str
    task: str
    repeat: int
    steps: list[dict[str, Any]] = field(default_factory=list)
    final_message: str = ""
    final_code: str = ""
    code_source: str = "none"  # final_message, last_run, none
    stated_line: str = ""
    stated: dict[str, str] = field(default_factory=dict)
    usage: dict[str, int] = field(default_factory=dict)
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    model_calls: int = 0
    tool_calls: int = 0
    stop: str = ""  # answered, out_of_runs_no_answer, error
    error: str = ""
    simulated: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def format_tool_result(r: ExecResult) -> str:
    status = f"exit code {r.exit_code}" if r.killed_by is None else f"killed: {r.killed_by}"
    out = r.stdout[:TOOL_STDOUT_CHARS]
    if len(r.stdout) > TOOL_STDOUT_CHARS or r.stdout_truncated:
        out += "\n...[stdout cut]"
    err = "\n".join(r.stderr.strip().splitlines()[-15:])
    return f"{status}\nstdout:\n{out}\nstderr (last lines):\n{err}"


def _finish(run: AgentRun, message: str, last_run_code: str) -> None:
    run.final_message = message
    blocks = code_blocks(message)
    if blocks:
        run.final_code, run.code_source = blocks[-1].strip(), "final_message"
    elif last_run_code:
        run.final_code, run.code_source = last_run_code, "last_run"
    lines = FINAL_RE.findall(prose(message))
    run.stated_line = lines[-1].strip() if lines else ""
    run.stated = extract_answers(prose(message))


def run_agent(
    task: Task,
    arm: str,
    client: LLMClient,
    repeat: int = 0,
    *,
    sandbox: _Runner | None = None,
    max_runs: int = 6,
    max_tokens: int = 3000,
    tables: Path = TABLES,
) -> AgentRun:
    if arm not in ARMS:
        raise ValueError(arm)
    run = AgentRun(arm=arm, model=client.model, task=task.key, repeat=repeat, simulated=client.simulated)
    system = agent_system(task, arm, max_runs)
    messages: list[dict[str, Any]] = [{"role": "user", "content": [{"text": task_message(task)}]}]
    usage = Usage()
    t0 = time.perf_counter()
    last_run_code = ""
    try:
        if arm == "oneshot":
            resp = client.converse(system, messages, max_tokens=max_tokens)
            usage.add(resp.usage)
            run.model_calls = 1
            run.steps.append({"type": "model", "text": resp.text, "latency_ms": resp.latency_ms})
            _finish(run, resp.text, "")
            run.stop = "answered"
        else:
            sb = sandbox or MacSandbox(Limits())
            files = {task.file_name: tables / task.file_name}
            out_of_runs = False
            while True:
                resp = client.converse(system, messages, tools=[RUN_PYTHON_TOOL], max_tokens=max_tokens)
                usage.add(resp.usage)
                run.model_calls += 1
                uses = resp.tool_uses
                run.steps.append(
                    {
                        "type": "model",
                        "text": resp.text,
                        "tool_calls": [u.get("input", {}).get("code", "") for u in uses],
                        "latency_ms": resp.latency_ms,
                    }
                )
                messages.append({"role": "assistant", "content": resp.content})
                if not uses:
                    _finish(run, resp.text, last_run_code)
                    run.stop = "answered"
                    break
                if out_of_runs:
                    _finish(run, resp.text, last_run_code)
                    run.stop = "out_of_runs_no_answer"
                    break
                results = []
                for u in uses:
                    code = str(u.get("input", {}).get("code", ""))
                    if run.tool_calls >= max_runs:
                        text = "Run limit reached; this call was not executed."
                    else:
                        r = sb.run(code, files)
                        run.tool_calls += 1
                        text = format_tool_result(r)
                        if r.ok:
                            last_run_code = code
                        run.steps.append(
                            {
                                "type": "tool",
                                "code": code,
                                "exit_code": r.exit_code,
                                "killed_by": r.killed_by,
                                "stdout": r.stdout[:TOOL_STDOUT_CHARS],
                                "stderr_tail": "\n".join(r.stderr.strip().splitlines()[-8:]),
                                "wall_ms": r.wall_ms,
                            }
                        )
                    results.append({"toolResult": {"toolUseId": u["toolUseId"], "content": [{"text": text}]}})
                content: list[dict[str, Any]] = list(results)
                if run.tool_calls >= max_runs:
                    out_of_runs = True
                    content.append({"text": OUT_OF_RUNS})
                messages.append({"role": "user", "content": content})
    except Exception as exc:  # noqa: BLE001 - recorded, the run counts as failed
        run.stop = "error"
        run.error = f"{type(exc).__name__}: {exc}"[:500]
    run.latency_ms = round((time.perf_counter() - t0) * 1000, 1)
    run.usage = usage.as_dict()
    run.cost_usd = usage.cost(client.model)
    return run
