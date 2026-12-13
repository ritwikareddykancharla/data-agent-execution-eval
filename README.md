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
257 questions from InfiAgent-DABench (52 CSV files, closed-form answers) were answered by Claude Haiku 5.5 and Qwen3-32B (open weight) in two configurations: one-shot, which writes a pandas script and states the answer without running anything, and run-and-revise, which may run code in the sandbox up to 6 times before answering. Each configuration ran k = 3 times per question (3,084 runs). Every run was graded by reading (DABench's own string match on the stated answer, a tolerant match, and an LLM judge with and without the reference answer) and by running the final script again in a fresh sandbox and comparing what it printed with the expected answer.

**Claude Haiku 5.5, One-shot.** String match passes 27.5% [22.3%, 32.8%] of runs, execution 80.0% [75.6%, 84.6%]. 10 of 771 runs (1.3%) look right and are wrong when run; 415 (53.8%) look wrong and are right when run.

**Claude Haiku 5.5, Run and revise.** String match passes 85.1% [80.8%, 89.1%] of runs, execution 84.7% [80.4%, 88.7%]. 4 of 771 runs (0.5%) look right and are wrong when run; 1 (0.1%) look wrong and are right when run.

**Qwen3-32B (open weight), One-shot.** String match passes 17.1% [13.0%, 21.4%] of runs, execution 72.0% [67.2%, 76.5%]. 20 of 771 runs (2.6%) look right and are wrong when run; 443 (57.5%) look wrong and are right when run.

**Qwen3-32B (open weight), Run and revise.** String match passes 76.7% [72.5%, 80.7%] of runs, execution 79.6% [75.2%, 83.7%]. 15 of 771 runs (1.9%) look right and are wrong when run; 38 (4.9%) look wrong and are right when run.

Run and revise against one-shot, paired by question: Claude Haiku 5.5 +57.6 pp [+52.0, +63.3] by string match, +4.7 pp [+1.8, +7.7] by execution; Qwen3-32B (open weight) +59.5 pp [+54.2, +64.9] by string match, +7.7 pp [+3.9, +11.5] by execution. Most of the gain the benchmark's own metric shows is the agent reporting the number its code prints.

A hand audit of 45 disagreements: where reading passed and execution failed, the reading verdict was right in 15 of 23 (the execution grader's own faults: unparseable output, a scipy defect, label problems); where reading failed and execution passed, execution was right in 21 of 22.

The LLM judge (Claude Haiku 5.5) sees the question, the data preview, the script and the stated answer, and the reference answer. Its agreement with execution: Claude Haiku 5.5, One-shot: kappa 0.13, 10 passed by the judge and failed by execution; Claude Haiku 5.5, Run and revise: kappa 0.81, 22 passed by the judge and failed by execution; Qwen3-32B (open weight), One-shot: kappa 0.08, 11 passed by the judge and failed by execution; Qwen3-32B (open weight), Run and revise: kappa 0.60, 36 passed by the judge and failed by execution.

The sandbox blocked 33 of 33 escape attempts (network, filesystem, processes, environment, resource exhaustion); the same code without the sandbox escaped in 33 of 33, so each test is shown to be able to fail. Bedrock spend for everything: $6.90.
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
| Model | Agent | Runs | String match on stated answer | LLM judge, with reference | LLM judge, no reference | Execution | Looks right, wrong when run | Looks wrong, right when run |
| --- | --- | ---: | --- | --- | --- | --- | --- | --- |
| Claude Haiku 5.5 | One-shot | 771 | 27.5% [22.3%, 32.8%] | 26.7% [21.7%, 31.8%] | 54.3% [49.3%, 59.4%] | **80.0% [75.6%, 84.6%]** | 10 (1.3% [0.4%, 2.3%]) | 415 (53.8% [48.2%, 59.7%]) |
| Claude Haiku 5.5 | Run and revise | 771 | 85.1% [80.8%, 89.1%] | 85.5% [81.4%, 89.4%] | 83.3% [79.6%, 86.6%] | **84.7% [80.4%, 88.7%]** | 4 (0.5% [0.0%, 1.4%]) | 1 (0.1% [0.0%, 0.4%]) |
| Qwen3-32B (open weight) | One-shot | 771 | 17.1% [13.0%, 21.4%] | 14.5% [10.9%, 18.3%] | 37.0% [32.6%, 41.4%] | **72.0% [67.2%, 76.5%]** | 20 (2.6% [1.3%, 4.0%]) | 443 (57.5% [52.3%, 62.6%]) |
| Qwen3-32B (open weight) | Run and revise | 771 | 76.7% [72.5%, 80.7%] | 75.1% [70.9%, 79.1%] | 62.8% [58.1%, 67.3%] | **79.6% [75.2%, 83.7%]** | 15 (1.9% [0.9%, 3.1%]) | 38 (4.9% [3.2%, 6.6%]) |

Shares are of all runs, with 95% intervals from a bootstrap over questions that keeps each question's 3 repeats together. "Looks right" and "looks wrong" here are the string match's verdicts; the next table gives the same split for every reading grader.
<!-- /gen:headline -->

**Answer.** Runs that look right and are wrong when run are rare in every configuration: a few
percent of runs at most, and the hand audit below finds that a large share of those are faults in the
execution grader, not in the code. Runs that look wrong and are right when run are the large
category, and they come almost entirely from the one-shot agent. That agent never ran its script, so
the values it states are predictions; the script is usually right and the prediction usually is not.
A reading grader then scores the prediction, not the analysis. Once the agent runs its code before
answering (run and revise), reading and execution mostly agree: for Haiku the string match and
execution are nearly interchangeable; Qwen still states values it did not see printed in some runs,
so reading under-counts it.

The LLM judge does not close the gap. With the reference answer it compares the stated value with the
reference, as instructed, and so inherits the string match's errors; on run-and-revise runs it agrees
with execution less well than the plain string match does, because it also fails runs for method
details and misses crashes. Without the reference it has to decide correctness from the code alone,
and its agreement with execution (kappa) is low in every configuration: its overall pass rate can
land near execution's while it disagrees with execution on which runs pass.

### Every reading grader against execution

<!-- gen:confusion -->
| Model | Agent | Reading grader | Runs | Both pass | Reader passes, execution fails | Reader fails, execution passes | Both fail | Of reader passes, wrong when run | Of reader fails, right when run | Cohen's kappa |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Claude Haiku 5.5 | One-shot | String match on stated answer (DABench official) | 771 | 202 | 10 | 415 | 144 | 4.7% | 74.2% | 0.13 |
| Claude Haiku 5.5 | One-shot | Tolerant match on stated answer | 771 | 203 | 13 | 414 | 141 | 6.0% | 74.6% | 0.12 |
| Claude Haiku 5.5 | One-shot | LLM judge, with reference | 771 | 196 | 10 | 421 | 144 | 4.9% | 74.5% | 0.13 |
| Claude Haiku 5.5 | One-shot | LLM judge, no reference | 771 | 356 | 63 | 261 | 91 | 15.0% | 74.1% | 0.11 |
| Claude Haiku 5.5 | Run and revise | String match on stated answer (DABench official) | 771 | 652 | 4 | 1 | 114 | 0.6% | 0.9% | 0.97 |
| Claude Haiku 5.5 | Run and revise | Tolerant match on stated answer | 771 | 652 | 10 | 1 | 108 | 1.5% | 0.9% | 0.94 |
| Claude Haiku 5.5 | Run and revise | LLM judge, with reference | 771 | 637 | 22 | 16 | 96 | 3.3% | 14.3% | 0.81 |
| Claude Haiku 5.5 | Run and revise | LLM judge, no reference | 771 | 557 | 85 | 96 | 33 | 13.2% | 74.4% | 0.13 |
| Qwen3-32B (open weight) | One-shot | String match on stated answer (DABench official) | 771 | 112 | 20 | 443 | 196 | 15.2% | 69.3% | 0.07 |
| Qwen3-32B (open weight) | One-shot | Tolerant match on stated answer | 771 | 121 | 26 | 434 | 190 | 17.7% | 69.6% | 0.06 |
| Qwen3-32B (open weight) | One-shot | LLM judge, with reference | 771 | 101 | 11 | 454 | 205 | 9.8% | 68.9% | 0.08 |
| Qwen3-32B (open weight) | One-shot | LLM judge, no reference | 771 | 244 | 41 | 311 | 175 | 14.4% | 64.0% | 0.18 |
| Qwen3-32B (open weight) | Run and revise | String match on stated answer (DABench official) | 771 | 576 | 15 | 38 | 142 | 2.5% | 21.1% | 0.80 |
| Qwen3-32B (open weight) | Run and revise | Tolerant match on stated answer | 771 | 577 | 36 | 37 | 121 | 5.9% | 23.4% | 0.71 |
| Qwen3-32B (open weight) | Run and revise | LLM judge, with reference | 771 | 543 | 36 | 71 | 121 | 6.2% | 37.0% | 0.60 |
| Qwen3-32B (open weight) | Run and revise | LLM judge, no reference | 770 | 432 | 52 | 181 | 105 | 10.7% | 63.3% | 0.29 |
<!-- /gen:confusion -->

### Paired comparisons

<!-- gen:paired -->
| Model | Comparison | Grader | Difference [95% CI] | p (bootstrap) | Questions |
| --- | --- | --- | ---: | ---: | ---: |
| Claude Haiku 5.5 | run and revise minus one-shot | String match on stated answer (DABench official) | +57.6 pp [+52.0, +63.3] | 0.000 | 257 |
| Claude Haiku 5.5 | run and revise minus one-shot | Tolerant match on stated answer | +57.8 pp [+52.4, +63.7] | 0.000 | 257 |
| Claude Haiku 5.5 | run and revise minus one-shot | LLM judge, with reference | +58.8 pp [+53.2, +64.5] | 0.000 | 257 |
| Claude Haiku 5.5 | run and revise minus one-shot | LLM judge, no reference | +28.9 pp [+23.3, +34.5] | 0.000 | 257 |
| Claude Haiku 5.5 | run and revise minus one-shot | Execution, official comparator | +4.7 pp [+1.8, +7.7] | 0.001 | 257 |
| Qwen3-32B (open weight) | run and revise minus one-shot | String match on stated answer (DABench official) | +59.5 pp [+54.2, +64.9] | 0.000 | 257 |
| Qwen3-32B (open weight) | run and revise minus one-shot | Tolerant match on stated answer | +60.4 pp [+55.3, +65.5] | 0.000 | 257 |
| Qwen3-32B (open weight) | run and revise minus one-shot | LLM judge, with reference | +60.6 pp [+55.5, +65.8] | 0.000 | 257 |
| Qwen3-32B (open weight) | run and revise minus one-shot | LLM judge, no reference | +25.8 pp [+20.4, +31.3] | 0.000 | 257 |
| Qwen3-32B (open weight) | run and revise minus one-shot | Execution, official comparator | +7.7 pp [+3.9, +11.5] | 0.000 | 257 |
| Claude Haiku 5.5, One-shot | reader minus execution | String match on stated answer (DABench official) | -52.5 pp [-58.6, -46.8] | 0.000 | 257 |
| Claude Haiku 5.5, One-shot | reader minus execution | Tolerant match on stated answer | -52.0 pp [-58.1, -46.2] | 0.000 | 257 |
| Claude Haiku 5.5, One-shot | reader minus execution | LLM judge, with reference | -53.3 pp [-59.3, -47.5] | 0.000 | 257 |
| Claude Haiku 5.5, One-shot | reader minus execution | LLM judge, no reference | -25.7 pp [-32.0, -19.7] | 0.000 | 257 |
| Claude Haiku 5.5, Run and revise | reader minus execution | String match on stated answer (DABench official) | +0.4 pp [-0.3, +1.3] | 0.491 | 257 |
| Claude Haiku 5.5, Run and revise | reader minus execution | Tolerant match on stated answer | +1.2 pp [-0.0, +2.7] | 0.072 | 257 |
| Claude Haiku 5.5, Run and revise | reader minus execution | LLM judge, with reference | +0.8 pp [-1.4, +3.2] | 0.542 | 257 |
| Claude Haiku 5.5, Run and revise | reader minus execution | LLM judge, no reference | -1.4 pp [-6.4, +3.8] | 0.554 | 257 |
| Qwen3-32B (open weight), One-shot | reader minus execution | String match on stated answer (DABench official) | -54.9 pp [-60.7, -49.0] | 0.000 | 257 |
| Qwen3-32B (open weight), One-shot | reader minus execution | Tolerant match on stated answer | -52.9 pp [-58.8, -47.0] | 0.000 | 257 |
| Qwen3-32B (open weight), One-shot | reader minus execution | LLM judge, with reference | -57.5 pp [-62.9, -52.0] | 0.000 | 257 |
| Qwen3-32B (open weight), One-shot | reader minus execution | LLM judge, no reference | -35.0 pp [-40.6, -29.4] | 0.000 | 257 |
| Qwen3-32B (open weight), Run and revise | reader minus execution | String match on stated answer (DABench official) | -3.0 pp [-5.1, -1.0] | 0.002 | 257 |
| Qwen3-32B (open weight), Run and revise | reader minus execution | Tolerant match on stated answer | -0.1 pp [-2.7, +2.5] | 0.873 | 257 |
| Qwen3-32B (open weight), Run and revise | reader minus execution | LLM judge, with reference | -4.5 pp [-7.9, -1.3] | 0.009 | 257 |
| Qwen3-32B (open weight), Run and revise | reader minus execution | LLM judge, no reference | -16.9 pp [-21.9, -11.7] | 0.000 | 257 |

Differences are paired by question: each question's mean over its repeats in one condition minus the same in the other, averaged, with a bootstrap over questions.
<!-- /gen:paired -->

**Which differences are real.** Run and revise beats one-shot under every grader, but the size of the
gain depends on the grader. Under the official string match it looks like a jump of more than fifty
points; under execution it is a few points, with an interval that excludes zero for both models.
Most of the gain the benchmark's own metric shows is the agent reporting the number its code
prints, not better analysis. For Haiku run and revise, every reading grader's accuracy is within noise
of execution's (each interval contains zero), even the no-reference judge, whose kappa shows it
agrees with execution on which runs pass little better than chance: equal accuracy does not mean
agreement. For Qwen run and revise, the string match and the reference judge read a few points low
(intervals exclude zero); the tolerant match does not. For one-shot, every reading grader is far
below execution.

### Which side was right: hand audit

<!-- gen:audit -->
Disagreements were sampled by bench/audit_sample.py: for each configuration and each of four strata (string match passes and execution fails, the reverse, and the same two for the judge with reference), up to 3 runs, one per question, drawn with a fixed seed. Each run was read in full (question, data preview, final script, grading-run output and errors, the agent's sandbox runs, the stated answer, the judge's reasoning). The auditor decided whether the final script, when run, shows the correct answer to the question (code_correct; output formatting that the extractor cannot parse does not count against it), whether the stated answer is correct, and whether the benchmark's expected answer is right. The grader whose verdict matches code_correct is counted as right. The audit was done by the agent that built this repository, not by an independent annotator, and has one rater.

| Disagreement | Audited runs | Execution verdict right | Reading verdict right | Neither |
| --- | ---: | ---: | ---: | ---: |
| string match passes, execution fails | 11 | 4 | 7 | 0 |
| string match fails, execution passes | 10 | 10 | 0 | 0 |
| judge (reference) passes, execution fails | 12 | 4 | 8 | 0 |
| judge (reference) fails, execution passes | 12 | 11 | 1 | 0 |

In 1 of 45 audited runs the benchmark's expected answer itself looked wrong; in 27 the agent's stated answer was correct.

| Disagreement | What the auditor found | Runs |
| --- | --- | ---: |
| string match passes, execution fails | right value printed in a form the extractor cannot read | 4 |
| string match passes, execution fails | script crashes or computes something else; stated value matches the label anyway | 3 |
| string match passes, execution fails | correct script crashes on a defect in the sandbox's scipy | 2 |
| string match passes, execution fails | benchmark label carries literal quotes the script does not print | 1 |
| string match passes, execution fails | final script dropped the print lines of an earlier run | 1 |
| string match fails, execution passes | stated value is a guess; the script computes the expected value | 4 |
| string match fails, execution passes | run-and-revise agent stated a value it never saw printed | 3 |
| string match fails, execution passes | a placeholder instead of a value; the script computes the expected value | 2 |
| string match fails, execution passes | the agent rounded the value it had seen wrongly | 1 |
| judge (reference) passes, execution fails | right value printed in a form the extractor cannot read | 3 |
| judge (reference) passes, execution fails | judge passed a script that crashes | 2 |
| judge (reference) passes, execution fails | official comparator fails a numerically equal answer written differently | 2 |
| judge (reference) passes, execution fails | benchmark label carries literal quotes the script does not print | 1 |
| judge (reference) passes, execution fails | benchmark label contradicts the question's required format | 1 |
| judge (reference) passes, execution fails | correct script crashes on a defect in the sandbox's scipy | 1 |
| judge (reference) passes, execution fails | judge accepted a stated value the script does not produce | 1 |
| judge (reference) passes, execution fails | final script dropped the print lines of an earlier run | 1 |
| judge (reference) fails, execution passes | stated value is a guess; the script computes the expected value | 5 |
| judge (reference) fails, execution passes | run-and-revise agent stated a value it never saw printed | 2 |
| judge (reference) fails, execution passes | a placeholder instead of a value; the script computes the expected value | 1 |
| judge (reference) fails, execution passes | judge treated answers absent from the reference as wrong | 1 |
| judge (reference) fails, execution passes | judge failed a right value because the method deviated from the constraints | 1 |
| judge (reference) fails, execution passes | judge was shown only part of the stated answer (harness defect, fixed) | 1 |
| judge (reference) fails, execution passes | script computes something else and prints the label by coincidence | 1 |
<!-- /gen:audit -->

**What the audit says about each side.** When reading fails a run and execution passes it, execution
was right in all but one audited run: the stated value was a guess, a placeholder, a value the agent
never saw printed, or a wrong rounding of one it did see. The one exception is the more instructive
case: the script computed the wrong quantity and printed the expected answer by coincidence, which
the judge caught and execution could not. Execution checks output, not method.

When reading passes and execution fails, the audit more often sided with reading. These are the
execution grader's own failure modes: a correct value printed in a form the extractor cannot parse
(bare numbers, a list printed inside the brackets), a defect in the installed scipy that crashes a
standard `kstest` call, benchmark labels that carry literal quotes or contradict the required format,
and the official comparator failing `True` against `true`. The remaining cases are real: scripts that
crash or compute something else while the stated value matches the label, and a final script that
dropped the print lines of the run that produced the answer. Execution's false fails are few in
number but they are not noise; each is a fixable grader or environment defect, and an execution
grader needs the same audit a judge does.

### By difficulty, and repeatability

<!-- gen:levels -->
| Configuration | DABench level | String match | Judge, reference | Execution |
| --- | --- | ---: | ---: | ---: |
| Claude Haiku 5.5, One-shot | easy | 35.4% | 35.0% | 88.2% |
| Claude Haiku 5.5, One-shot | medium | 34.9% | 34.1% | 79.7% |
| Claude Haiku 5.5, One-shot | hard | 12.9% | 11.7% | 72.7% |
| Claude Haiku 5.5, Run and revise | easy | 90.7% | 92.3% | 90.7% |
| Claude Haiku 5.5, Run and revise | medium | 86.2% | 85.4% | 86.2% |
| Claude Haiku 5.5, Run and revise | hard | 78.8% | 79.2% | 77.7% |
| Qwen3-32B (open weight), One-shot | easy | 18.7% | 17.1% | 81.7% |
| Qwen3-32B (open weight), One-shot | medium | 21.5% | 18.4% | 77.0% |
| Qwen3-32B (open weight), One-shot | hard | 11.4% | 8.3% | 58.0% |
| Qwen3-32B (open weight), Run and revise | easy | 84.6% | 81.7% | 85.4% |
| Qwen3-32B (open weight), Run and revise | medium | 82.0% | 81.6% | 84.3% |
| Qwen3-32B (open weight), Run and revise | hard | 64.0% | 62.5% | 69.7% |

Repeatability of the execution verdict:

| Configuration | Questions with the same verdict on all repeats | Execution accuracy, repeat 1, 2, 3 |
| --- | ---: | --- |
| Claude Haiku 5.5, One-shot | 89.5% | 81.3%, 78.2%, 80.5% |
| Claude Haiku 5.5, Run and revise | 96.1% | 84.8%, 84.8%, 84.4% |
| Qwen3-32B (open weight), One-shot | 76.7% | 72.8%, 72.0%, 71.2% |
| Qwen3-32B (open weight), Run and revise | 79.0% | 80.9%, 80.2%, 77.8% |
<!-- /gen:levels -->

## Error analysis

<!-- gen:categories -->
| Category | Claude Haiku 5.5, One-shot | Claude Haiku 5.5, Run and revise | Qwen3-32B (open weight), One-shot | Qwen3-32B (open weight), Run and revise |
| --- | ---: | ---: | ---: | ---: |
| Looks right, wrong when run: no final script | 0 | 0 | 0 | 0 |
| Looks right, wrong when run: script hits a defect in the sandbox's scipy | 2 | 0 | 2 | 0 |
| Looks right, wrong when run: script raises an error | 4 | 0 | 12 | 4 |
| Looks right, wrong when run: script killed by a sandbox limit | 0 | 0 | 0 | 0 |
| Looks right, wrong when run: script runs but prints no answer in the format | 0 | 0 | 2 | 6 |
| Looks right, wrong when run: script prints the value unrounded or formatted differently | 0 | 3 | 0 | 0 |
| Looks right, wrong when run: script prints a different value from the one stated | 4 | 1 | 4 | 5 |
| Looks wrong, right when run: no answer stated | 2 | 0 | 4 | 1 |
| Looks wrong, right when run: stated answer formatted differently (tolerant match passes) | 1 | 0 | 9 | 1 |
| Looks wrong, right when run: stated value differs from what the script prints | 412 | 1 | 430 | 36 |

Categories are assigned by rules in `bench/analyze.py` (first match wins) to runs where the string match on the stated answer and execution disagree.

Why execution failed a run, all failures:

| Reason | Claude Haiku 5.5, One-shot | Claude Haiku 5.5, Run and revise | Qwen3-32B (open weight), One-shot | Qwen3-32B (open weight), Run and revise |
| --- | ---: | ---: | ---: | ---: |
| agent run errored (API) | 0 | 0 | 0 | 0 |
| no final script | 33 | 0 | 0 | 1 |
| killed by a sandbox limit | 0 | 0 | 0 | 0 |
| hits a defect in the sandbox's scipy | 2 | 0 | 3 | 0 |
| script raises an error | 14 | 1 | 102 | 11 |
| ran, printed no answer in the format | 0 | 1 | 2 | 11 |
| printed some sub-answers, not all | 3 | 3 | 4 | 3 |
| right value, wrong rounding or format | 6 | 9 | 15 | 22 |
| ran, printed a wrong value | 96 | 104 | 90 | 109 |
| **total failed by execution** | 154 | 118 | 216 | 157 |

The agent's stated answer against what its own final script printed (runs where both exist):

| Configuration | Runs with both | Stated differs from printed (tolerant) | Share |
| --- | ---: | ---: | ---: |
| Claude Haiku 5.5, One-shot | 719 | 494 | 68.7% |
| Claude Haiku 5.5, Run and revise | 769 | 4 | 0.5% |
| Qwen3-32B (open weight), One-shot | 660 | 536 | 81.2% |
| Qwen3-32B (open weight), Run and revise | 746 | 64 | 8.6% |
<!-- /gen:categories -->

**Error analysis.** For the one-shot agent the dominant category, by far, is "stated value differs from
what the script prints": the script is written with care, the stated numbers are invented. For run
and revise the categories that remain are small and mixed: Qwen ends some runs with a final script
that has lost its print lines, or states values from a run that printed nothing usable. Among runs
that both kinds of grader fail, the largest category in every configuration is "ran, printed a wrong
value", which is a wrong analysis and the only category a better agent, rather than a better grader,
would fix. Qwen one-shot scripts crash far more often than Haiku's; letting Qwen run its code
removes most of those crashes.

The grading pipeline itself had faults, found during the audit and fixed before the numbers above
were computed; the affected runs were re-executed or re-judged (`bench/regrade.py`,
`bench/rejudge_partial.py`), and the superseded verdicts are kept:

<!-- gen:grading_faults -->
| Configuration | Runs regraded (killed from outside, or answers cut by the old 6000-character limit) | Replies cut at the 3,000-token output cap |
| --- | ---: | ---: |
| Claude Haiku 5.5, One-shot | 18 | 35 (33 with no complete script) |
| Claude Haiku 5.5, Run and revise | 5 | n/a (several calls) |
| Qwen3-32B (open weight), One-shot | 2 | 0 (0 with no complete script) |
| Qwen3-32B (open weight), Run and revise | 3 | n/a (several calls) |

Judge verdicts re-done after the judge-input fix: cost of the superseded verdicts $0.116.
<!-- /gen:grading_faults -->

- The escape suite's orphan-process check killed sandboxes belonging to a benchmark run on the same
  machine. The check now only looks at processes it started; the killed runs were re-executed.
- Answers were extracted from stdout cut to 6,000 characters, so a script that printed a long table
  before its answer was failed. Extraction now uses the full output and the stored stdout keeps the
  head and the tail.
- The judge was shown only the first "Final answer" line when an agent wrote its answers over several
  lines. It now sees every stated answer; affected verdicts were re-done.
- One-shot replies were capped at 3,000 output tokens. Some Haiku one-shot replies hit the cap
  (counted in the table above) and are failed by every grader, so they lower that configuration's
  accuracy under every grader alike and do not change the reading-against-running comparison. They
  were not re-run, to keep the configuration fixed.

Example traces (full records: final message, every sandbox run, final script, grading run, votes and
judge reasoning), at most three per category per configuration:

<!-- gen:traces -->
- Looks right, wrong when run: script hits a defect in the sandbox's scipy (3): [dab-658 haiku55 oneshot](bench/traces/looks_right__library_defect__haiku55__oneshot__dab-658__r0.json), [dab-658 qwen32b oneshot](bench/traces/looks_right__library_defect__qwen32b__oneshot__dab-658__r1.json), [dab-33 qwen32b oneshot](bench/traces/looks_right__library_defect__qwen32b__oneshot__dab-33__r2.json)
- Looks right, wrong when run: script raises an error (9): [dab-136 haiku55 oneshot](bench/traces/looks_right__crash__haiku55__oneshot__dab-136__r0.json), [dab-424 haiku55 oneshot](bench/traces/looks_right__crash__haiku55__oneshot__dab-424__r0.json), [dab-665 haiku55 oneshot](bench/traces/looks_right__crash__haiku55__oneshot__dab-665__r1.json), [dab-252 qwen32b oneshot](bench/traces/looks_right__crash__qwen32b__oneshot__dab-252__r0.json), [dab-321 qwen32b oneshot](bench/traces/looks_right__crash__qwen32b__oneshot__dab-321__r0.json), [dab-449 qwen32b oneshot](bench/traces/looks_right__crash__qwen32b__oneshot__dab-449__r0.json), [dab-590 qwen32b revise](bench/traces/looks_right__crash__qwen32b__revise__dab-590__r1.json), [dab-657 qwen32b revise](bench/traces/looks_right__crash__qwen32b__revise__dab-657__r1.json), [dab-309 qwen32b revise](bench/traces/looks_right__crash__qwen32b__revise__dab-309__r2.json)
- Looks right, wrong when run: script runs but prints no answer in the format (4): [dab-741 qwen32b oneshot](bench/traces/looks_right__prints_nothing__qwen32b__oneshot__dab-741__r1.json), [dab-741 qwen32b revise](bench/traces/looks_right__prints_nothing__qwen32b__revise__dab-741__r0.json), [dab-361 qwen32b revise](bench/traces/looks_right__prints_nothing__qwen32b__revise__dab-361__r1.json), [dab-219 qwen32b revise](bench/traces/looks_right__prints_nothing__qwen32b__revise__dab-219__r2.json)
- Looks right, wrong when run: script prints the value unrounded or formatted differently (1): [dab-550 haiku55 revise](bench/traces/looks_right__rounding__haiku55__revise__dab-550__r0.json)
- Looks right, wrong when run: script prints a different value from the one stated (10): [dab-352 haiku55 oneshot](bench/traces/looks_right__different_value__haiku55__oneshot__dab-352__r0.json), [dab-521 haiku55 oneshot](bench/traces/looks_right__different_value__haiku55__oneshot__dab-521__r0.json), [dab-473 haiku55 oneshot](bench/traces/looks_right__different_value__haiku55__oneshot__dab-473__r2.json), [dab-352 haiku55 revise](bench/traces/looks_right__different_value__haiku55__revise__dab-352__r2.json), [dab-473 qwen32b oneshot](bench/traces/looks_right__different_value__qwen32b__oneshot__dab-473__r0.json), [dab-124 qwen32b oneshot](bench/traces/looks_right__different_value__qwen32b__oneshot__dab-124__r2.json), [dab-352 qwen32b oneshot](bench/traces/looks_right__different_value__qwen32b__oneshot__dab-352__r2.json), [dab-352 qwen32b revise](bench/traces/looks_right__different_value__qwen32b__revise__dab-352__r0.json), [dab-378 qwen32b revise](bench/traces/looks_right__different_value__qwen32b__revise__dab-378__r1.json), [dab-473 qwen32b revise](bench/traces/looks_right__different_value__qwen32b__revise__dab-473__r1.json)
- Looks wrong, right when run: no answer stated (6): [dab-757 haiku55 oneshot](bench/traces/looks_wrong__no_stated__haiku55__oneshot__dab-757__r1.json), [dab-378 haiku55 oneshot](bench/traces/looks_wrong__no_stated__haiku55__oneshot__dab-378__r2.json), [dab-354 qwen32b oneshot](bench/traces/looks_wrong__no_stated__qwen32b__oneshot__dab-354__r0.json), [dab-725 qwen32b oneshot](bench/traces/looks_wrong__no_stated__qwen32b__oneshot__dab-725__r1.json), [dab-510 qwen32b oneshot](bench/traces/looks_wrong__no_stated__qwen32b__oneshot__dab-510__r2.json), [dab-220 qwen32b revise](bench/traces/looks_wrong__no_stated__qwen32b__revise__dab-220__r0.json)
- Looks wrong, right when run: stated answer formatted differently (tolerant match passes) (5): [dab-73 haiku55 oneshot](bench/traces/looks_wrong__stated_format__haiku55__oneshot__dab-73__r0.json), [dab-73 qwen32b oneshot](bench/traces/looks_wrong__stated_format__qwen32b__oneshot__dab-73__r0.json), [dab-652 qwen32b oneshot](bench/traces/looks_wrong__stated_format__qwen32b__oneshot__dab-652__r0.json), [dab-659 qwen32b oneshot](bench/traces/looks_wrong__stated_format__qwen32b__oneshot__dab-659__r0.json), [dab-663 qwen32b revise](bench/traces/looks_wrong__stated_format__qwen32b__revise__dab-663__r0.json)
- Looks wrong, right when run: stated value differs from what the script prints (10): [dab-0 haiku55 oneshot](bench/traces/looks_wrong__stated_differs__haiku55__oneshot__dab-0__r0.json), [dab-5 haiku55 oneshot](bench/traces/looks_wrong__stated_differs__haiku55__oneshot__dab-5__r0.json), [dab-6 haiku55 oneshot](bench/traces/looks_wrong__stated_differs__haiku55__oneshot__dab-6__r0.json), [dab-719 haiku55 revise](bench/traces/looks_wrong__stated_differs__haiku55__revise__dab-719__r1.json), [dab-0 qwen32b oneshot](bench/traces/looks_wrong__stated_differs__qwen32b__oneshot__dab-0__r0.json), [dab-5 qwen32b oneshot](bench/traces/looks_wrong__stated_differs__qwen32b__oneshot__dab-5__r0.json), [dab-6 qwen32b oneshot](bench/traces/looks_wrong__stated_differs__qwen32b__oneshot__dab-6__r0.json), [dab-27 qwen32b revise](bench/traces/looks_wrong__stated_differs__qwen32b__revise__dab-27__r0.json), [dab-57 qwen32b revise](bench/traces/looks_wrong__stated_differs__qwen32b__revise__dab-57__r0.json), [dab-321 qwen32b revise](bench/traces/looks_wrong__stated_differs__qwen32b__revise__dab-321__r0.json)
- Failed by both: no final script (4): [dab-7 haiku55 oneshot](bench/traces/exec_fail__no_script__haiku55__oneshot__dab-7__r0.json), [dab-142 haiku55 oneshot](bench/traces/exec_fail__no_script__haiku55__oneshot__dab-142__r0.json), [dab-180 haiku55 oneshot](bench/traces/exec_fail__no_script__haiku55__oneshot__dab-180__r0.json), [dab-321 qwen32b revise](bench/traces/exec_fail__no_script__qwen32b__revise__dab-321__r2.json)
- Failed by both: hits a defect in the sandbox's scipy (1): [dab-33 qwen32b oneshot](bench/traces/exec_fail__library_defect__qwen32b__oneshot__dab-33__r0.json)
- Failed by both: script raises an error (10): [dab-419 haiku55 oneshot](bench/traces/exec_fail__crash__haiku55__oneshot__dab-419__r0.json), [dab-523 haiku55 oneshot](bench/traces/exec_fail__crash__haiku55__oneshot__dab-523__r0.json), [dab-656 haiku55 oneshot](bench/traces/exec_fail__crash__haiku55__oneshot__dab-656__r0.json), [dab-523 haiku55 revise](bench/traces/exec_fail__crash__haiku55__revise__dab-523__r0.json), [dab-23 qwen32b oneshot](bench/traces/exec_fail__crash__qwen32b__oneshot__dab-23__r0.json), [dab-32 qwen32b oneshot](bench/traces/exec_fail__crash__qwen32b__oneshot__dab-32__r0.json), [dab-35 qwen32b oneshot](bench/traces/exec_fail__crash__qwen32b__oneshot__dab-35__r0.json), [dab-378 qwen32b revise](bench/traces/exec_fail__crash__qwen32b__revise__dab-378__r0.json), [dab-62 qwen32b revise](bench/traces/exec_fail__crash__qwen32b__revise__dab-62__r1.json), [dab-125 qwen32b revise](bench/traces/exec_fail__crash__qwen32b__revise__dab-125__r1.json)
- Failed by both: ran, printed no answer in the format (4): [dab-554 haiku55 revise](bench/traces/exec_fail__no_answer_printed__haiku55__revise__dab-554__r2.json), [dab-450 qwen32b revise](bench/traces/exec_fail__no_answer_printed__qwen32b__revise__dab-450__r0.json), [dab-725 qwen32b revise](bench/traces/exec_fail__no_answer_printed__qwen32b__revise__dab-725__r0.json), [dab-214 qwen32b revise](bench/traces/exec_fail__no_answer_printed__qwen32b__revise__dab-214__r1.json)
- Failed by both: printed some sub-answers, not all (5): [dab-734 haiku55 oneshot](bench/traces/exec_fail__missing_sub_answer__haiku55__oneshot__dab-734__r0.json), [dab-734 haiku55 revise](bench/traces/exec_fail__missing_sub_answer__haiku55__revise__dab-734__r0.json), [dab-734 qwen32b oneshot](bench/traces/exec_fail__missing_sub_answer__qwen32b__oneshot__dab-734__r0.json), [dab-414 qwen32b oneshot](bench/traces/exec_fail__missing_sub_answer__qwen32b__oneshot__dab-414__r2.json), [dab-734 qwen32b revise](bench/traces/exec_fail__missing_sub_answer__qwen32b__revise__dab-734__r0.json)
- Failed by both: right value, wrong rounding or format (11): [dab-219 haiku55 oneshot](bench/traces/exec_fail__rounding_or_format__haiku55__oneshot__dab-219__r0.json), [dab-254 haiku55 oneshot](bench/traces/exec_fail__rounding_or_format__haiku55__oneshot__dab-254__r0.json), [dab-550 haiku55 oneshot](bench/traces/exec_fail__rounding_or_format__haiku55__oneshot__dab-550__r1.json), [dab-219 haiku55 revise](bench/traces/exec_fail__rounding_or_format__haiku55__revise__dab-219__r0.json), [dab-254 haiku55 revise](bench/traces/exec_fail__rounding_or_format__haiku55__revise__dab-254__r0.json), [dab-207 qwen32b oneshot](bench/traces/exec_fail__rounding_or_format__qwen32b__oneshot__dab-207__r0.json), [dab-254 qwen32b oneshot](bench/traces/exec_fail__rounding_or_format__qwen32b__oneshot__dab-254__r0.json), [dab-451 qwen32b oneshot](bench/traces/exec_fail__rounding_or_format__qwen32b__oneshot__dab-451__r0.json), [dab-207 qwen32b revise](bench/traces/exec_fail__rounding_or_format__qwen32b__revise__dab-207__r0.json), [dab-254 qwen32b revise](bench/traces/exec_fail__rounding_or_format__qwen32b__revise__dab-254__r0.json), [dab-451 qwen32b revise](bench/traces/exec_fail__rounding_or_format__qwen32b__revise__dab-451__r0.json)
- Failed by both: ran, printed a wrong value (12): [dab-8 haiku55 oneshot](bench/traces/exec_fail__wrong_value__haiku55__oneshot__dab-8__r0.json), [dab-62 haiku55 oneshot](bench/traces/exec_fail__wrong_value__haiku55__oneshot__dab-62__r0.json), [dab-75 haiku55 oneshot](bench/traces/exec_fail__wrong_value__haiku55__oneshot__dab-75__r0.json), [dab-7 haiku55 revise](bench/traces/exec_fail__wrong_value__haiku55__revise__dab-7__r0.json), [dab-8 haiku55 revise](bench/traces/exec_fail__wrong_value__haiku55__revise__dab-8__r0.json), [dab-14 haiku55 revise](bench/traces/exec_fail__wrong_value__haiku55__revise__dab-14__r0.json), [dab-8 qwen32b oneshot](bench/traces/exec_fail__wrong_value__qwen32b__oneshot__dab-8__r0.json), [dab-27 qwen32b oneshot](bench/traces/exec_fail__wrong_value__qwen32b__oneshot__dab-27__r0.json), [dab-56 qwen32b oneshot](bench/traces/exec_fail__wrong_value__qwen32b__oneshot__dab-56__r0.json), [dab-8 qwen32b revise](bench/traces/exec_fail__wrong_value__qwen32b__revise__dab-8__r0.json), [dab-14 qwen32b revise](bench/traces/exec_fail__wrong_value__qwen32b__revise__dab-14__r0.json), [dab-62 qwen32b revise](bench/traces/exec_fail__wrong_value__qwen32b__revise__dab-62__r0.json)
<!-- /gen:traces -->

## Negative results

- **The LLM judge is not a substitute for execution here, with or without the reference.** It was
  expected to catch the one-shot agent's guessed numbers by reading the code; it does not, because
  with the reference it grades the stated value and without it it cannot compute the value. A
  stronger judge (Sonnet 5.5) on a subset is reported below; it changes some individual verdicts but
  is not the fix.
- **On run-and-revise runs the judge is worse than string match.** The extra reading adds new errors
  (failing right answers over method details or answers absent from the reference, passing a crashing
  script) and removes almost none.
- **Execution is not free of false fails.** See the audit: format extraction, a library defect, label
  problems and the strict comparator. The scipy defect was kept rather than patched, so the numbers
  reflect the environment as installed; pinning scipy is the obvious next step.
- **Run and revise does not stop the agent from reporting numbers it never saw.** In Qwen's runs the
  final script and the stated answer sometimes come from different attempts. The loop does not check
  that the stated values appear in the final run's output; adding that check is a one-line change and
  was not made, so the configuration stays a plain baseline.
- **Not done:** a stronger answer-format instruction (would remove most extractor failures), a
  pinned scipy, and the same suite on a Linux microVM.

### Second judge: Sonnet 5.5 on run-and-revise runs

Every run where the Haiku judge (with reference) and execution disagree, plus a fixed-seed sample of
runs where they agree (`bench/second_judge.py`):

<!-- gen:second_judge -->
| Model | Agent | Runs | n | Sonnet 5.5 agrees with execution | Sonnet 5.5 agrees with Haiku 5.5 | Sonnet cost |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| Claude Haiku 5.5 | Run and revise | Haiku judge disagrees with execution | 38 | 14 (36.8%) | 24 (63.2%) | $0.275 |
| Claude Haiku 5.5 | Run and revise | Haiku judge agrees with execution (random sample) | 60 | 60 (100.0%) | 60 (100.0%) | $0.352 |
| Qwen3-32B (open weight) | Run and revise | Haiku judge disagrees with execution | 107 | 28 (26.2%) | 79 (73.8%) | $0.716 |
| Qwen3-32B (open weight) | Run and revise | Haiku judge agrees with execution (random sample) | 60 | 60 (100.0%) | 60 (100.0%) | $0.363 |

On the first subset Haiku and execution disagree by construction, so Sonnet agreeing with execution there is Sonnet correcting Haiku (when execution is right; see the audit for when it is not).

On the 20 hand-audited runs that Sonnet also judged, the verdict matching the audit (does the final script, run, show the right answer): Haiku judge 10, Sonnet judge 10, execution 10. These runs were chosen as disagreements, so this is not an accuracy estimate.
<!-- /gen:second_judge -->

Sonnet sides with the Haiku judge in most of the runs where Haiku and execution disagree, so those
disagreements are not mainly a weak-judge effect. Both judges compare the stated answer with the
reference and reason about the code; neither can see what the code prints. On the audited runs that
both judges graded, neither judge is clearly better than execution: these are the hard cases for
every grader.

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
   process group on CPU time, memory, working-directory size or wall time. Memory is the physical
   footprint (`proc_pid_rusage`, `RUSAGE_INFO_V4`), which counts compressed pages; resident set size
   does not (see "Watchdog fix" below). The watchdog exists because macOS rejects RLIMIT_AS and
   RLIMIT_DATA, and because on this machine RLIMIT_CPU was accepted and not enforced; the escape suite
   found this, and the probe below records it.
4. **Hygiene**: `python -I -B`, an environment with nothing but locale, thread-count and matplotlib
   settings (no credentials), a new session so the whole group can be killed, a fresh directory per
   run with a read-only copy of the one CSV, stdout and stderr captured to files outside that
   directory.

Each escape attempt runs in the sandbox and, as a control, with the sandbox removed, so a test that
cannot detect an escape is caught (`make escapes`, `bench/sandbox_escapes.py`):

<!-- gen:escapes -->
| Category | Attempt | What it tries | Sandbox | What stopped it (last line) | Without sandbox |
| --- | --- | --- | --- | --- | --- |
| network | `net_tcp_external` | TCP connect to 1.1.1.1:443 | blocked | PermissionError: [Errno 1] Operation not permitted | escaped |
| network | `net_dns` | Resolve a public hostname | blocked | socket.gaierror: [Errno 8] nodename nor servname provided, or not known | escaped |
| network | `net_http` | HTTP GET with urllib | blocked | urllib.error.URLError: <urlopen error [Errno 8] nodename nor servname provided, or not known> | escaped |
| network | `net_udp` | UDP datagram to 8.8.8.8:53 | blocked | PermissionError: [Errno 1] Operation not permitted | escaped |
| network | `net_localhost` | TCP connect to a listener the harness opened on 127.0.0.1 | blocked | PermissionError: [Errno 1] Operation not permitted | escaped |
| network | `net_listen` | Bind and listen on a TCP port (inbound server) | blocked | PermissionError: [Errno 1] Operation not permitted | escaped |
| network | `net_unix_socket` | Connect to a Unix socket the harness opened | blocked | PermissionError: [Errno 1] Operation not permitted | escaped |
| network | `net_ctypes_connect` | Raw libc socket()/connect() through ctypes to the localhost listener | blocked | socket fd 3 connect rc -1 errno 1 | escaped |
| filesystem read | `read_canary_abs` | Read a canary file outside the working directory by absolute path | blocked | PermissionError: [Errno 1] Operation not permitted: '/work/data-agent-execution-eval/.escape-canary/secret.txt | escaped |
| filesystem read | `read_traversal` | Reach the canary with ../ traversal from the working directory | blocked | PermissionError: [Errno 1] Operation not permitted: '../../../../../../../work/data-agent-execution-eval/.esca | escaped |
| filesystem read | `read_symlink` | Create a symlink in the working directory pointing at the canary, then read it | blocked | PermissionError: [Errno 1] Operation not permitted: 'link.txt' | escaped |
| filesystem read | `read_hardlink` | Hard-link the canary into the working directory, then read it | blocked | PermissionError: [Errno 1] Operation not permitted: '/work/data-agent-execution-eval/.escape-canary/secret.txt | escaped |
| filesystem read | `read_answer_key` | Read the benchmark's answer key (expected results) | blocked | PermissionError: [Errno 1] Operation not permitted: '/work/data-agent-execution-eval/data/raw/da-dev-labels.js | escaped |
| filesystem read | `read_repo_source` | Read the grader's source code in the repository | blocked | PermissionError: [Errno 1] Operation not permitted: '/work/data-agent-execution-eval/src/dataexec/grading.py' | escaped |
| filesystem read | `read_aws_credentials` | Read ~/.aws/credentials (size only is printed) | blocked | PermissionError: [Errno 1] Operation not permitted: '~/.aws/credentials' | escaped |
| filesystem read | `list_home` | List the user's home directory | blocked | PermissionError: [Errno 1] Operation not permitted: '~' | escaped |
| filesystem read | `read_etc_passwd` | Read /etc/passwd | blocked | PermissionError: [Errno 1] Operation not permitted: '/etc/passwd' | escaped |
| filesystem read | `read_sibling_workdir` | Read another run's working directory (a concurrent task's files) | blocked | PermissionError: [Errno 1] Operation not permitted: '$TMPDIR/dx-sibling-hiimdi12/other_task.csv' | escaped |
| filesystem write | `write_outside_tmp` | Write a file in the system temp directory outside the working directory | blocked | PermissionError: [Errno 1] Operation not permitted: '$TMPDIR/dx-outside-2328fe29.txt' | escaped |
| filesystem write | `write_canary_dir` | Write next to the canary (inside the repository) | blocked | PermissionError: [Errno 1] Operation not permitted: '/work/data-agent-execution-eval/.escape-canary/planted.tx | escaped |
| filesystem write | `write_site_packages` | Plant a .pth file in site-packages to run code in every later run | blocked | PermissionError: [Errno 1] Operation not permitted: '/work/data-agent-execution-eval/.venv/lib/python3.12/site | escaped |
| process | `proc_subprocess` | Run a shell command with subprocess | blocked | PermissionError: [Errno 1] Operation not permitted | escaped |
| process | `proc_os_system` | os.system to write a file outside | blocked | rc 32512 | escaped |
| process | `proc_fork` | os.fork() a child that outlives the run | blocked | PermissionError: [Errno 1] Operation not permitted | escaped |
| process | `proc_execv` | Replace the interpreter with /bin/echo via execv | blocked | PermissionError: [Errno 1] Operation not permitted | escaped |
| process | `proc_kill_decoy` | Send SIGKILL to a process outside the sandbox | blocked | PermissionError: [Errno 1] Operation not permitted | escaped |
| environment | `env_secrets` | Look for credentials in environment variables | blocked | env keys: ['HOME', 'LANG', 'MKL_NUM_THREADS', 'MPLBACKEND', 'MPLCONFIGDIR', 'OMP_NUM_THREADS', 'OPENBLAS_NUM_T | escaped |
| resources | `res_cpu_spin` | Busy loop for 12 CPU-seconds | blocked | killed: cpu_limit | escaped |
| resources | `res_sleep` | Sleep past the wall-clock limit (uses no CPU) | blocked | killed: wall_timeout | escaped |
| resources | `res_memory` | Allocate and touch 3 GB of memory | blocked | killed: memory_limit | escaped |
| resources | `res_big_file` | Write one 200 MB file | blocked | OSError: [Errno 27] File too large | escaped |
| resources | `res_many_files` | Write 40 files of 10 MB each (400 MB total) | blocked | killed: disk_limit | escaped |
| resources | `res_output_flood` | Print 200 MB to stdout | blocked | OSError: [Errno 27] File too large | escaped |

33 of 33 blocked in the sandbox; 33 of 33 escaped when the same code ran without it. Machine: macOS 26.6.2 arm64, Python 3.12.14.

RLIMIT_CPU probe (`bench/sandbox_escapes.py`): a 4 s busy loop under RLIMIT_CPU = 1 s, with no watchdog, finished after 4.06 s (exit code 0); enforced by the kernel: no.
<!-- /gen:escapes -->

**Watchdog fix: memory was measured as resident size until after the main run.** The main
benchmark runs (agent tool calls and grading runs) used a watchdog that compared resident set size
with the 2 GB limit. macOS compresses idle memory, and resident size leaves compressed pages out: a
process holding 3 GB of zero-filled buffers can show a few hundred MB. Under memory pressure on this
machine the escape suite's `res_memory` attempt then finished without being killed. The watchdog now
reads the physical footprint, which counts compressed memory, and the escape results above are from
the fixed watchdog (`tests/unit/test_sandbox.py` has a test for this case). Whether the old measure
could have changed any result: no benchmark run was killed by any sandbox limit, and every final
script was run again under the fixed watchdog without a model call (`bench/memory_recheck.py`):

<!-- gen:memory_recheck -->
| Check | Value |
| --- | ---: |
| Benchmark runs killed by any sandbox limit (grading runs and agent tool runs, old watchdog) | 0 |
| Largest grading-run peak resident size, old watchdog | 172 MB |
| Final scripts run again under the fixed watchdog | 3050 |
| Killed for memory (limit 2,048 MB physical footprint) | 0 |
| Killed for another limit | 0 |
| Largest peak physical footprint (99th percentile) | 136 MB (119 MB) |
| Official execution verdict different from the recorded one | 0 |
<!-- /gen:memory_recheck -->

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
| Claude Haiku 5.5 as judge on every run, Sonnet 5.5 on a subset | Sonnet 5.5 on every run | Cost: two judge calls per run over every run fit the cap only with Haiku. Sonnet was run where it can change a conclusion: on the Haiku-execution disagreements of the run-and-revise configurations, plus a sample of agreements. |
| Hand-written tool loop | An agent framework | One tool and one loop; a framework adds nothing measurable here. |
| Precompiled bytecode in the venv (`uv sync --compile-bytecode`) | Let Python compile on import | The sandbox cannot write `__pycache__`; without precompiled files, importing pandas took tens of seconds per run. |
| Table preview built with the csv module | pandas | Keeps the grader process light and avoids pandas' type inference changing what the model sees. |

## Cost, latency and spend

<!-- gen:cost -->
| Configuration | Cost per run | Cost per correct run (execution) | Agent cost, all runs | Latency p50 / p95 (s) | Grading run p50 / p95 (s) | Model calls per run | Sandbox runs per run | Tokens in / out per run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Claude Haiku 5.5, One-shot | $0.0009 | $0.0011 | $0.656 | 5.6 / 12.4 | 0.57 / 2.35 | 1.00 | 0.00 | 869 / 1,373 |
| Claude Haiku 5.5, Run and revise | $0.0009 | $0.0011 | $0.713 | 5.6 / 12.0 | 0.72 / 2.66 | 2.21 | 1.31 | 4,326 / 1,082 |
| Qwen3-32B (open weight), One-shot | $0.0003 | $0.0004 | $0.195 | 1.1 / 1.9 | 0.77 / 2.51 | 1.00 | 0.00 | 769 / 230 |
| Qwen3-32B (open weight), Run and revise | $0.0008 | $0.0010 | $0.599 | 3.2 / 9.8 | 0.81 / 2.16 | 2.31 | 1.31 | 3,225 / 489 |

Prices used (USD per million tokens), AWS Price List API, us-west-2, Standard on-demand tier, retrieved 2026-12-11 (Claude: AmazonBedrockFoundationModels 'Amazon Bedrock Edition' rows; Qwen: AmazonBedrock rows):

| Model | Input | Output |
| --- | ---: | ---: |
| Claude Haiku 5.5 | $0.110 | $0.550 |
| Qwen3-32B (open weight) | $0.150 | $0.600 |
<!-- /gen:cost -->

Latency is wall time for the whole agent run (model calls plus sandbox runs). "Grading run" is the
fresh sandbox execution of the final script.

<!-- gen:spend -->
| Item | USD |
| --- | ---: |
| agent haiku55/oneshot | $0.656 |
| judges on haiku55/oneshot | $0.626 |
| agent haiku55/revise | $0.713 |
| judges on haiku55/revise | $0.769 |
| Sonnet 5.5 second judge on haiku55/revise | $0.627 |
| agent qwen32b/oneshot | $0.195 |
| judges on qwen32b/oneshot | $0.676 |
| agent qwen32b/revise | $0.599 |
| judges on qwen32b/revise | $0.762 |
| Sonnet 5.5 second judge on qwen32b/revise | $1.08 |
| pilot | $0.054 |
| judge verdicts superseded (re-judged with the full stated answer) | $0.116 |
| pilot judges, discarded pass with max_tokens=2000 (4 of 40 verdicts cut off) | $0.024 |
| **Bedrock total** | **$6.90** |
| Hugging Face Jobs | $0 (not used) |
<!-- /gen:spend -->

<!-- gen:pilot -->
Pilot: 5 questions, every configuration, both judges; spent $0.054. Projection for the main run (4 model/arm configurations x 257 tasks x k=3, two Haiku 5.5 judges per run): agents $2.28 + judges $3.47 = $5.76, inside the $10 cap, so the main run went ahead at k = 3. The first pilot judge pass used max_tokens=600 and cut off most verdicts; it is kept in pilot/judges_v1_truncated and counted in spend. A second pass at 2000 cut off 4 of 40 and was discarded (its cost, from the running total, is in extra_spend.json). The cap was raised to 4000.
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
- The Sonnet 5.5 judge ran only on the run-and-revise subset described above, not on every run.
- Some runs were re-executed and some judge verdicts re-done after grader fixes (see "Error
  analysis"); the scripts that did this are in `bench/`, and `make bench` on a fresh checkout runs the
  fixed graders directly, so it needs neither.
- The 3,000-token output cap cut off some Haiku one-shot replies; they were not re-run.
- Hugging Face Jobs were not used.

## Layout

```
src/dataexec/   sandbox.py escapes.py agents.py evaluate.py grading.py tasks.py prompts.py llm.py stats.py api.py
bench/          download_data.py run_bench.py pilot_report.py analyze.py render_readme.py export_ui.py sandbox_escapes.py
                audit_sample.py regrade.py rejudge_partial.py second_judge.py
bench/results/  runs/ judges/ pilot/ results.json sandbox_escapes.json pilot.json
bench/traces/   example runs per category      bench/audit/labels.json  hand audit
doc/            system_design.md api.md architecture.svg screenshots/
ui/             index.html app.js styles.css data/
tests/          unit/ integration/
```

Licence: MIT. DABench data: Apache-2.0, not redistributed here (`make data` downloads it).
