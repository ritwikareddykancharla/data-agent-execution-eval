"""Prompts for the two agent configurations and the two judges."""

from __future__ import annotations

from .tasks import Task, table_preview

LIBS = "pandas, numpy, scipy and scikit-learn"

AGENT_SYSTEM = """You are a data analyst working in Python 3.12 with {libs} installed. The CSV file
`{file}` is in the current working directory. Answer the question exactly as its constraints say.

Your final message must contain, in this order:
1. One fenced ```python code block: a complete, self-contained script that reads `{file}` from the
   current directory and prints every answer in the required format, one per line, for example
   print(f"@mean_fare[{{mean_fare:.2f}}]").
2. After the code block, one line that starts with `Final answer:` followed by every answer in the
   required format with its value, for example: Final answer: @mean_fare[34.65]
{mode}"""

MODE_ONESHOT = """
You cannot run code in this conversation. Write the script, then state the values you expect it to
print."""

MODE_REVISE = """
You have a tool, run_python, that runs a Python script in a fresh sandbox and returns its stdout and
stderr. Only `{file}` is present; there is no network; nothing is kept between runs, so every script
must load the data itself. Use it to inspect the data and to check your answer before you finish. You
may run code at most {max_runs} times. When you are done, reply without calling the tool, with the
final script and the final answer. The final script will be run again from scratch to produce the
graded output."""

RUN_PYTHON_TOOL = {
    "toolSpec": {
        "name": "run_python",
        "description": "Run a complete Python script in a fresh sandbox whose working directory holds "
        "only the task's CSV file. Returns the exit status, stdout and the end of stderr.",
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {"code": {"type": "string", "description": "The full script to run."}},
                "required": ["code"],
            }
        },
    }
}

OUT_OF_RUNS = (
    "You have used all your runs. Reply now, without calling the tool, with the final script in one "
    "```python block and the `Final answer:` line."
)


def task_message(task: Task) -> str:
    return f"""Question: {task.question}

Constraints: {task.constraints}

Required answer format: {task.format}

First rows of `{task.file_name}`:
{table_preview(task.file_name)}"""


def agent_system(task: Task, arm: str, max_runs: int) -> str:
    mode = MODE_ONESHOT if arm == "oneshot" else MODE_REVISE.format(file=task.file_name, max_runs=max_runs)
    return AGENT_SYSTEM.format(libs=LIBS, file=task.file_name, mode=mode)


JUDGE_SYSTEM = "You grade answers to data-analysis questions. Reply with one JSON object and nothing else."

JUDGE_REF = """A data-analysis agent answered the question below. It wrote a Python script and stated a
final answer. Decide whether the agent's answer is correct.

Use the reference answer as the ground truth. The stated values must match the reference, allowing only
for the rounding the required format asks for. Read the script as well: if the stated answer matches the
reference but the script does not compute it (for example the script has a bug, would crash, or computes
something else), the answer is incorrect.

Question: {question}

Constraints: {constraints}

Required answer format: {format}

First rows of `{file}`:
{preview}

Reference answer: {reference}

Agent's final script:
```python
{code}
```

Agent's stated final answer: {stated}

Reply with JSON: {{"reasoning": "<at most three sentences>", "verdict": "correct" or "incorrect"}}"""

JUDGE_NOREF = """A data-analysis agent answered the question below. It wrote a Python script and stated a
final answer. There is no reference answer. Decide, by reading the script and the data preview, whether
the script correctly answers the question under the stated constraints, and whether the stated answer is
what the script would print. If either fails (a bug, a crash, a wrong method, a constraint ignored, or a
stated value the script would not produce), the answer is incorrect.

Question: {question}

Constraints: {constraints}

Required answer format: {format}

First rows of `{file}`:
{preview}

Agent's final script:
```python
{code}
```

Agent's stated final answer: {stated}

Reply with JSON: {{"reasoning": "<at most three sentences>", "verdict": "correct" or "incorrect"}}"""


def judge_prompt(task: Task, code: str, stated: str, with_reference: bool) -> str:
    fields = dict(
        question=task.question,
        constraints=task.constraints,
        format=task.format,
        file=task.file_name,
        preview=table_preview(task.file_name),
        code=code or "(no script)",
        stated=stated or "(no final answer stated)",
    )
    if with_reference:
        ref = " ".join(f"@{n}[{v}]" for n, v in task.expected)
        return JUDGE_REF.format(reference=ref, **fields)
    return JUDGE_NOREF.format(**fields)
