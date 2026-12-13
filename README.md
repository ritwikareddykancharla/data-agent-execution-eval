# Grading a data-analysis agent by running its code instead of reading its answer

A data-analysis agent answers questions about CSV tables by writing pandas code. This repository
grades the same recorded runs two ways: by reading what the agent says (DABench's own string match
on the stated answer, a tolerant match, and an LLM judge that sees the code and the answer), and by
running the agent's final script again in an isolated macOS sandbox and comparing what it prints
with the expected result. It counts how often the two disagree, in which direction, and which side
is right when they do. The sandbox is tested with 33 escape attempts, each also run without the
sandbox as a control.

Design: [doc/system_design.md](doc/system_design.md). HTTP API: [doc/api.md](doc/api.md). The page in
`ui/` (served at `/` by `make serve`) has a case viewer for every disagreement.

![Case viewer](doc/screenshots/ui-light-1440-viewer.png)

## Contents

- [Summary](#summary)
- [Why this problem](#why-this-problem)
- [Results: reading against running](#results-reading-against-running)
- [Error analysis](#error-analysis)
- [Negative results](#negative-results)
- [The sandbox](#the-sandbox)
- [Benchmark choice](#benchmark-choice)
- [Decisions and trade-offs](#decisions-and-trade-offs)
- [Cost, latency and spend](#cost-latency-and-spend)
- [Architecture](#architecture)
- [Reproduce](#reproduce)
- [Related work in this portfolio](#related-work-in-this-portfolio)
- [Not verified, and scope](#not-verified-and-scope)

## Summary

<!-- gen:abstract -->
<!-- /gen:abstract -->

## Why this problem

Match-based grading was already known to be the wrong tool for code when execution-based
benchmarks started:

> "More fundamentally, match-based metrics are unable to account for the large and complex space of
> programs functionally equivalent to a reference solution."
>
> Mark Chen et al., [Evaluating Large Language Models Trained on Code](https://arxiv.org/abs/2107.03374) (2021)

Teams grading agents at scale describe the reading side failing in the way this repository measures:

> "Agents may not make these distinctions consistently on their own. They can focus on irrelevant
> details or miss a significant hallucination when the answer otherwise follows the expected format."
>
> Andrew Mager, Jason Varbedian, Uday Kiran Medisetty (Uber), [How Uber Evals 1 Million Agent Skill Invocations a Month](https://www.uber.com/us/en/blog/optimizing-ubers-agent-skills/) (2026)

and the execution side having its own cost:

> "Like earlier iterations of many coding benchmarks, we previously graded solutions by running them
> against a predefined suite of tests. [...] These overspecified tests became a bottleneck: for V1, we
> painstakingly audited and repaired test suites, and struggled to keep up."
>
> Ramp engineering, [Building LLM Judges to Judge LLMs](https://builders.ramp.com/post/building-llm-judges-to-judge-llms) (2026)

Running agent code needs a sandbox, and on macOS that means Seatbelt:

> "On macOS, Codex uses Seatbelt, Apple's kernel-enforced sandboxing mechanism. [...] Generating the
> correct SBPL is challenging because Apple does not document the language for third-party use."
>
> Michael Bolin (OpenAI), [Inside the Codex sandbox](https://openai.com/index/inside-the-codex-sandbox/) (2026)

What this repository measures: for a data-analysis agent with closed-form answers, how many runs a
reading grader passes that are wrong when the code runs, how many it fails that are right, whether
an LLM judge that can see the code closes that gap, and whether letting the agent run its own code
before answering changes the picture. It also measures whether a sandbox built from macOS parts
holds against the obvious ways out.

## Results: reading against running

**Question.** On the same recorded runs, how often does grading by reading the answer disagree with
grading by running the code, in each direction?

**Setup.** InfiAgent-DABench validation split, every question. Two agent configurations on two
models (Claude Haiku 5.5 and Qwen3-32B on Amazon Bedrock), three independent runs per question:

- *One-shot*: one model call, no tools. The agent writes a pandas script and states the values it
  expects the script to print. This is an assistant that answers analysis questions with code it has
  not run.
- *Run and revise*: the agent has a `run_python` tool that executes code in the sandbox with the
  CSV, up to 6 times, sees stdout and errors, and then gives its final script and answer. This is
  the baseline a competent engineer would build first for this task: a plain tool loop, no planner,
  no framework.

Both get the same prompt apart from one paragraph, the same question, constraints, answer format and
a five-row preview of the table. Graders: DABench's official comparator on the stated answer (the
benchmark's own metric), a tolerant comparator on the stated answer, Claude Haiku 5.5 as a judge
with and without the reference answer (it sees the question, data preview, final script and stated
answer), and execution (the final script run again in a fresh sandbox; its printed answer compared
with each comparator). Execution with the official comparator is the reference.

<!-- gen:headline -->
<!-- /gen:headline -->

INTERPRETATION_HEADLINE

### Every reading grader against execution

<!-- gen:confusion -->
<!-- /gen:confusion -->

### Paired comparisons

<!-- gen:paired -->
<!-- /gen:paired -->

INTERPRETATION_PAIRED

### Which side was right: hand audit

<!-- gen:audit -->
<!-- /gen:audit -->

INTERPRETATION_AUDIT

### By difficulty, and repeatability

<!-- gen:levels -->
<!-- /gen:levels -->

## Error analysis

<!-- gen:categories -->
<!-- /gen:categories -->

INTERPRETATION_ERRORS

Example traces (full records: final message, every sandbox run, final script, grading run, votes and
judge reasoning), at most three per category per configuration:

<!-- gen:traces -->
<!-- /gen:traces -->

## Negative results

NEGATIVE_RESULTS

## The sandbox

macOS on this machine has no Docker. The two options were a constrained local subprocess or Linux
isolation inside a Hugging Face Job; the local subprocess was chosen because the run-and-revise agent
executes code on every tool call, and sending each call to a remote job would add a network round
trip and job start-up to every step. The sandbox has four layers (`src/dataexec/sandbox.py`):

1. **Seatbelt** (`/usr/bin/sandbox-exec -p <profile>`), a profile generated per run that starts from
   `(deny default)` and allows only: executing the interpreter (each path in its symlink chain);
   reading the Python installation, the virtualenv, `/System`, `/usr/lib`, `/usr/share`, timezone data
   and a few device nodes; `stat` (not read) on the directories above them; reading and writing the
   run's own temporary directory. No network rule is granted, so all sockets fail, including to
   localhost and Unix sockets. `fork` and `exec` of anything else fail, and so do signals to other
   processes.
2. **rlimits** in the child before exec: file size (64 MB, which also bounds the captured stdout),
   open files, no core dumps, CPU time.
3. **A watchdog thread** in the parent that samples the process tree every 20 ms and kills the
   process group on CPU time, resident memory, working-directory size or wall time. It exists because
   macOS rejects RLIMIT_AS and RLIMIT_DATA, and because on this machine RLIMIT_CPU was accepted and
   not enforced; the escape suite found this, and the probe below records it.
4. **Hygiene**: `python -I -B`, an environment with nothing but locale, thread-count and matplotlib
   settings (no credentials), a new session so the whole group can be killed, a fresh directory per
   run with a read-only copy of the one CSV, stdout and stderr captured to files outside that
   directory.

Each escape attempt runs in the sandbox and, as a control, with the sandbox removed, so a test that
cannot detect an escape is caught (`make escapes`, `bench/sandbox_escapes.py`):

<!-- gen:escapes -->
<!-- /gen:escapes -->

**Why this is enough here, and what it does not cover.** The code under test is model output for
questions about one CSV, not hostile code written against this sandbox. The kernel enforces the
policy, and the escape suite covers the routes such code would take by accident or on purpose:
network, reading the answer key or credentials, writing outside its directory, starting programs,
exhausting resources. What remains: Seatbelt is a policy on the host kernel, not a separate kernel,
so a kernel bug escapes it; `sandbox-exec` is marked deprecated by Apple although it still ships and
other tools rely on it; memory is sampled, so an allocation can overshoot for up to one 20 ms
interval; the process can list the names in `/` and `stat` the directories above the Python install
(dyld and imports need these). A service running untrusted code would put each run in a Linux
microVM (Firecracker or gVisor) with no network device, cgroup memory and CPU limits and a read-only
root, and keep this suite as its acceptance test.

## Benchmark choice

| Candidate | Checks | Runs here without Docker | Chosen |
| --- | --- | --- | --- |
| InfiAgent-DABench | closed-form `@name[value]` answers, official comparator | yes: CSV files and pandas | yes |
| DA-Code | per-task scripts comparing output files and tables | needs its Docker environment for many tasks | no |
| DSBench | answers and Kaggle-style submissions scored per task | large files, many tasks need a model-submission loop | no |
| DS-1000 | unit tests on code completions | yes, but it tests library-call completion, not analysis of a table | no |

DABench was chosen because its answers have a deterministic official comparator (so the execution
grader and the string-match grader can share it exactly), its tables are small public CSV files, and
it needs nothing beyond pandas, numpy, scipy and scikit-learn. The download script pins the InfiAgent
repository to commit `3d6c4a70198e0a41fadf539f5b43c88b8c1a2d9c` and checks SHA-256 sums of the 55 files
(`bench/dataset/checksums.json`). DABench is Apache-2.0.

## Decisions and trade-offs

| Decision | Alternative | Why |
| --- | --- | --- |
| Seatbelt + rlimits + watchdog on macOS | Hugging Face Job with Linux namespaces per run | Every tool call in the run-and-revise loop executes code; a remote job per call adds seconds and a network hop to each step. The escape suite shows the local layers hold for this threat model. |
| Watchdog for CPU and memory | rlimits alone | macOS rejects RLIMIT_AS / RLIMIT_DATA, and RLIMIT_CPU was not enforced on this machine (probe in the escape results). |
| Run the final script again in a fresh sandbox for grading | Reuse the agent's last tool output | The agent's own run could have been on different code; a fresh run of the submitted script is what a user would get. |
| One extractor and two comparators shared by reading and execution graders | Separate parsers per grader | A disagreement then comes only from where the answer came from, not from parsing differences. |
| DABench's official comparator as the reference | Tolerant comparator as the reference | It is the benchmark's published metric. The tolerant variant is reported beside it so rounding effects are visible. |
| Judge sees the code and the stated answer | Judge sees only the answer | The brief asks for a judge "looking at the code and answer"; it is the strongest reading grader that does not execute. Run with and without the reference answer. |
| Claude Haiku 5.5 as judge | Sonnet 5.5 | Cost: two judge calls per run over every run fit the cap only with Haiku. A stronger judge is listed under negative results and next steps. |
| Hand-written tool loop | An agent framework | One tool and one loop; a framework adds nothing measurable here. |
| Precompiled bytecode in the venv (`uv sync --compile-bytecode`) | Let Python compile on import | The sandbox cannot write `__pycache__`; without precompiled files, importing pandas took tens of seconds per run. |
| Table preview built with the csv module | pandas | Keeps the grader process light and avoids pandas' type inference changing what the model sees. |

## Cost, latency and spend

<!-- gen:cost -->
<!-- /gen:cost -->

Latency is wall time for the whole agent run (model calls plus sandbox runs). "Grading run" is the
fresh sandbox execution of the final script.

<!-- gen:spend -->
<!-- /gen:spend -->

<!-- gen:pilot -->
<!-- /gen:pilot -->

## Architecture

![Architecture](doc/architecture.svg)

Source: `doc/make_architecture.py` writes `doc/architecture.excalidraw`; `make diagram` renders the SVG.

## Reproduce

```sh
make install          # uv sync --compile-bytecode (Python 3.12)
make test             # unit and integration tests, offline; sandbox tests need macOS
make data             # DABench files at the pinned commit, SHA-256 checked
make escapes          # the 33 escape attempts -> bench/results/sandbox_escapes.json
export AWS_PROFILE=<profile> AWS_REGION=us-west-2
make bench-pilot      # 5 questions, all configurations and judges, cost projection
make bench            # main run (resumable, stops at --budget), judges, analysis
make analyze          # results.json, bench/traces/, README tables, ui/data/
make serve            # http://localhost:8000
```

Bedrock requests are capped at 6 in flight with exponential backoff on throttling. Bootstrap seed:
20261213. Model sampling uses each model's default temperature, so repeats differ; the repeatability
table above shows by how much.

## Related work in this portfolio

`text2sql-catalog-abstention` executes SQL for one BIRD agent to score it; this repository instead
compares execution grading with reading graders on the same runs and builds and attacks the sandbox
that execution needs. `eval-harness-ci` calibrates a Qwen judge against 60 human-labelled RAG items;
here the judge is checked against execution, not human labels. `agent-harness-eval-platform` runs 40
synthetic coding tasks; this uses a public benchmark with tabular data. `judge-calibration-disagreement`
compares LLM judges with expert preferences on open-ended answers, where no execution check exists.

## Not verified, and scope

- The Dockerfile and docker-compose.yml are unbuilt: Docker is not installed on this machine. In a
  Linux container the sandbox class is unavailable (it needs `sandbox-exec`), so `/v1/execute` would
  need a Linux backend this repository does not include.
- CI runs on `macos-latest` so the sandbox tests run there; it has not been run, because nothing was
  pushed.
- The hand audit was done by the agent that built this repository, reading each case; it is not an
  independent annotation and has no second rater.
- Results hold for DABench's closed-form questions over small CSV files. Open-ended analysis (plots,
  written conclusions) has no executable check, and this repository does not claim anything about it.
- Hugging Face Jobs were not used.

## Layout

```
src/dataexec/   sandbox.py escapes.py agents.py evaluate.py grading.py tasks.py prompts.py llm.py stats.py api.py
bench/          download_data.py run_bench.py pilot_report.py analyze.py render_readme.py export_ui.py sandbox_escapes.py
bench/results/  runs/ judges/ pilot/ results.json sandbox_escapes.json pilot.json
bench/traces/   example runs per category      bench/audit/labels.json  hand audit
doc/            system_design.md api.md architecture.svg screenshots/
ui/             index.html app.js styles.css data/
tests/          unit/ integration/
```

Licence: MIT. DABench data: Apache-2.0, not redistributed here (`make data` downloads it).
