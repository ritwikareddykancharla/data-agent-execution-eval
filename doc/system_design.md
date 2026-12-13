# System design

## What the system does

It runs a data-analysis agent on InfiAgent-DABench questions, records what the agent says and the
script it wrote, and grades each run six ways: four graders read (string match and tolerant match on
the stated answer, an LLM judge with and without the reference answer) and two run (the final script
is executed again in a fresh sandbox and its printed answer is compared with the expected answer). The
question the repository answers is how often the reading graders and the execution graders disagree,
in which direction, and which side is right when they do.

## Components

| Module | Role |
| --- | --- |
| `src/dataexec/sandbox.py` | `MacSandbox`: Seatbelt profile via `sandbox-exec`, rlimits, a watchdog thread, scrubbed environment, throwaway working directory. `UnsandboxedRunner` for the escape-suite control. |
| `src/dataexec/escapes.py` | 33 escape attempts and the harness that runs each in the sandbox and without it, with side-effect checks (canary files, a listener, a decoy process, leftover processes). |
| `src/dataexec/tasks.py` | Loads DABench questions and labels; builds the table preview the agent sees (csv module, not pandas). |
| `src/dataexec/prompts.py` | Agent system prompts for the two configurations, the `run_python` tool spec, judge prompts. |
| `src/dataexec/agents.py` | `run_agent`: one-shot (one call) and run-and-revise (hand-written tool loop, at most 6 sandbox runs). Records every step. |
| `src/dataexec/grading.py` | DABench's answer extraction and `is_equal` (copied in behaviour), a tolerant comparator, per-question scoring. |
| `src/dataexec/evaluate.py` | Executes the final script, applies the four deterministic graders, calls judges, parses verdicts. |
| `src/dataexec/llm.py` | `BedrockClient` (Converse, retries with backoff on throttling, prompt caching on Anthropic models, at most 6 requests in flight), `ScriptedClient` for tests. |
| `src/dataexec/stats.py` | Cluster bootstrap over questions, paired differences, Wilson intervals. |
| `src/dataexec/api.py` | FastAPI: execute and grade a script against a task, show the sandbox policy, serve the UI. |
| `bench/` | Download, pilot, main run, judges, analysis, README rendering, UI export, escape suite. |

## The sandbox

macOS has no containers on this machine and the brief rules out Docker, so isolation is layered:

1. **Seatbelt profile** (`sandbox-exec -p`), generated per run. `(deny default)`, then allow only:
   executing the interpreter (every path in its symlink chain); reading the Python installation, the
   virtualenv, `/System`, `/usr/lib`, `/usr/share`, timezone data and a few device files; `stat` (not
   read) on the ancestors of those paths so imports resolve; reading and writing the run's own working
   directory. Everything else is denied by the kernel, including all network operations, `fork` and
   `exec` of other programs, signals to other processes, reads of the home directory, the repository and
   the answer key, and writes anywhere else.
2. **rlimits** set in the child before `exec`: RLIMIT_FSIZE (64 MB per file, which also bounds the
   captured stdout and stderr files), RLIMIT_NOFILE, no core files, RLIMIT_CPU.
3. **Watchdog** in the parent, sampling every 20 ms: CPU seconds and memory of the process tree
   (physical footprint from `proc_pid_rusage(RUSAGE_INFO_V4)`, which counts compressed pages; resident
   size elsewhere; the main benchmark ran with resident size, see the README), working-directory size every 200 ms, and the wall clock. It kills the process group on any
   limit. It exists because macOS rejects RLIMIT_AS and RLIMIT_DATA with EINVAL and, on the machine this
   was built on (macOS 26.6), accepted RLIMIT_CPU without enforcing it; the escape suite found the
   second problem (a 12 s busy loop under a 5 s limit finished), and `bench/sandbox_escapes.py` records
   a probe of it.
4. **Process hygiene**: `python -I -B` (no user site-packages, no `PYTHON*` variables, no bytecode
   writes), a scrubbed environment (no credentials), `start_new_session` so the whole group can be
   killed, and the group is killed after every run even when it exits cleanly.

Limits used for agent and grading runs: 60 s wall, 60 CPU-seconds, 2 GB memory (physical footprint), 64 MB per file,
256 MB per working directory. The escape suite uses tighter CPU and memory limits so it finishes fast.

What this does not give: a separate kernel. Seatbelt is a policy on the host kernel; a kernel bug would
escape it, which a VM (Firecracker, gVisor) would contain. `sandbox-exec` is marked deprecated by Apple,
although it still ships and other tools use it. The memory limit is sampled, so a very fast allocation
can exceed 2 GB for up to one 20 ms interval before the kill. The interpreter can list the names in `/`
(dyld needs to read the root directory). A production service would run these jobs in a Linux microVM
with no network device, cgroup limits for memory and CPU, and a read-only root filesystem.

## The two agent configurations

Both see the same system prompt apart from one paragraph, the same question, constraints and required
answer format, and the first five rows of the CSV with a row count. Both must end with one fenced
Python script that prints the answers in DABench's `@name[value]` format and a `Final answer:` line.

- **One-shot**: one call, no tools. It must state the values it expects the script to print. This is
  what an assistant that writes analysis code and reports an answer without running it does.
- **Run and revise**: a `run_python` tool, at most 6 runs, each in a fresh sandbox with only the CSV.
  It sees exit status, stdout (first 4000 characters) and the last stderr lines, and revises. After the
  sixth run it is told to answer; if it still calls the tool, the run ends with the last successful
  script and no stated answer.

## Graders

- `read_string`: DABench's own metric. Extract every `@name[value]` from the final message with code
  blocks removed; a question is correct if every expected sub-answer is equal under DABench's `is_equal`
  (exact string, or floats within 1e-6).
- `read_tolerant`: the same, with a comparator that ignores case and whitespace and accepts a number
  that rounds to the label at the label's precision.
- `judge_ref` / `judge_noref`: Claude Haiku 5.5 with the question, constraints, format, data preview,
  final script and stated answer, with or without the reference answer, replying with JSON.
- `exec_string` / `exec_tolerant`: run the final script in a fresh sandbox, extract `@name[value]` from
  stdout, compare with each comparator.

The reading and execution graders share the extraction and comparators, so a difference between
`read_string` and `exec_string` comes only from the source of the answer: what the agent said, or what
its code printed.

## Fairness and failure handling

- Repeats are independent agent runs (k = 3), with the models' default sampling.
- A Bedrock error that survives 10 retries marks the run `error`; the runner retries `error` runs on
  the next invocation, so the final files have none unless stated.
- Judges that return no parsable verdict count as no vote and are reported.
- Execution grading is deterministic up to the script itself; scripts that use randomness without a
  seed can print different values on the grading run than on the agent's own run, which is one of the
  disagreement categories looked for in the audit.

## Data flow

```
DABench question + CSV ──> agent (Bedrock) ──run_python──> sandbox ──stdout──> agent
                                 │
                                 └── final script + stated answer
                                         │                │
                                 fresh sandbox run    reading graders
                                         │                │
                                 printed answer ── compare with labels ── votes ── results.json ── README, UI
```
