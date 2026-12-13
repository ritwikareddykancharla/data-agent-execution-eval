from __future__ import annotations

from dataexec.agents import run_agent
from dataexec.evaluate import deterministic_votes, execute_final
from dataexec.llm import ScriptedClient, ScriptedTurn
from dataexec.sandbox import Limits, MacSandbox

from ..conftest import BUGGY, GOOD, macos_only


def _final(code: str, answer: str) -> str:
    return f"Done.\n```python\n{code}```\nFinal answer: @mean_fare[{answer}]"


def test_oneshot_records_code_and_stated_answer(toy_task):
    c = ScriptedClient([ScriptedTurn(text=_final(BUGGY, "30.10"))])
    run = run_agent(toy_task, "oneshot", c)
    assert run.stop == "answered" and run.model_calls == 1 and run.tool_calls == 0
    assert run.code_source == "final_message" and "df.fare" in run.final_code
    assert run.stated == {"mean_fare": "30.10"}
    assert run.stated_line == "@mean_fare[30.10]"
    assert run.simulated


@macos_only
def test_looks_right_but_wrong_when_run(toy_task, tables):
    c = ScriptedClient([ScriptedTurn(text=_final(BUGGY, "30.10"))])
    run = run_agent(toy_task, "oneshot", c)
    ex = execute_final(toy_task, run.final_code, MacSandbox(Limits(wall_s=30)), tables)
    v = deterministic_votes(toy_task, run.stated, ex["stdout"])
    assert v["read_string"]["correct"] and not v["exec_string"]["correct"]
    assert "AttributeError" in ex["stderr_tail"]


@macos_only
def test_revise_loop_runs_tool_then_answers(toy_task, tables):
    c = ScriptedClient(
        [
            ScriptedTurn(tool="run_python", tool_input={"code": BUGGY}),
            ScriptedTurn(tool="run_python", tool_input={"code": GOOD}),
            ScriptedTurn(text=_final(GOOD, "30.10")),
        ]
    )
    run = run_agent(toy_task, "revise", c, sandbox=MacSandbox(Limits(wall_s=30)), tables=tables)
    assert run.stop == "answered" and run.tool_calls == 2 and run.model_calls == 3
    tool_steps = [s for s in run.steps if s["type"] == "tool"]
    assert tool_steps[0]["exit_code"] == 1 and tool_steps[1]["stdout"].strip() == "@mean_fare[30.10]"
    # the second model call saw the error from the first run
    sent = str(c.calls[1][-1])
    assert "AttributeError" in sent


@macos_only
def test_revise_out_of_runs_falls_back_to_last_successful_code(toy_task, tables):
    c = ScriptedClient(
        [
            ScriptedTurn(tool="run_python", tool_input={"code": GOOD}),
            ScriptedTurn(tool="run_python", tool_input={"code": GOOD}),
            ScriptedTurn(tool="run_python", tool_input={"code": GOOD}),
        ]
    )
    run = run_agent(toy_task, "revise", c, sandbox=MacSandbox(Limits(wall_s=30)), max_runs=2, tables=tables)
    assert run.tool_calls == 2
    assert run.stop == "out_of_runs_no_answer"
    assert run.code_source == "last_run" and run.final_code == GOOD
    assert run.stated == {}
