"""Generates doc/architecture.excalidraw. Run from the repository root:

    python doc/make_architecture.py
    node ../scripts/excalidraw-render/render.mjs doc/architecture.excalidraw doc/architecture.svg

The file opens and edits normally at excalidraw.com. doc/architecture.svg is the rendered copy in the README.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from excal import (  # noqa: E402
    BG_BLUE,
    BG_GRAY,
    BG_GREEN,
    BG_RED,
    BG_YELLOW,
    RED,
    STROKE_BLUE,
    STROKE_GREEN,
    STROKE_YELLOW,
    Diagram,
)

d = Diagram()
d.title(
    "Grading a data-analysis agent by reading its answer vs running its code",
    "Black arrows: data and control.   Red dashed arrows: sandbox output fed back to the agent, and escape attempts.",
)

# inputs
d.box("q", 40, 180, 220, 100, "DABench question\n+ first rows of\nthe CSV", bg=BG_GRAY, size=15)
d.box("llm", 40, 380, 220, 100, "Bedrock Converse\nHaiku 5.5,\nQwen3-32B", bg=BG_GRAY, size=15)

# agent configurations
d.group(310, 140, 300, 360, "Agent configurations")
d.box(
    "one",
    330,
    180,
    260,
    110,
    "One-shot\nwrite script + state answer,\nno execution",
    bg=BG_BLUE,
    stroke=STROKE_BLUE,
    size=15,
)
d.box(
    "rev",
    330,
    320,
    260,
    150,
    "Run and revise\nrun_python up to 6 times,\nread stdout and errors,\nthen script + answer",
    bg=BG_BLUE,
    stroke=STROKE_BLUE,
    size=15,
)

# sandbox
d.box(
    "sb",
    700,
    170,
    260,
    290,
    "Sandbox (macOS)\n\nsandbox-exec, deny default\nno network, no fork/exec\nreads: Python + CSV only\nCPU, memory, disk,\nwall-clock limits\nfresh working directory",
    bg=BG_GREEN,
    stroke=STROKE_GREEN,
    size=15,
)
d.box(
    "esc",
    1070,
    170,
    260,
    130,
    "Escape suite\n33 attempts, each also\nrun without the sandbox",
    bg=BG_RED,
    stroke=RED,
    size=15,
)

# submission
d.box("sub", 330, 560, 260, 90, "Submission\nfinal script +\nstated answer", bg=BG_GRAY, size=15)

# graders
d.box(
    "read",
    330,
    720,
    260,
    120,
    "Reading graders\nstring match on stated answer,\nLLM judge with and\nwithout reference",
    bg=BG_BLUE,
    stroke=STROKE_BLUE,
    size=15,
)
d.box(
    "exe",
    700,
    720,
    260,
    120,
    "Execution grader\nrun final script fresh,\ncompare printed answer\nwith expected",
    bg=BG_GREEN,
    stroke=STROKE_GREEN,
    size=15,
)
d.box(
    "lab",
    1070,
    720,
    260,
    120,
    "Expected answers\nDABench labels\n(not readable from\ninside the sandbox)",
    bg=BG_YELLOW,
    stroke=STROKE_YELLOW,
    size=15,
)

d.box(
    "res",
    330,
    900,
    630,
    100,
    "Comparison: reading vs execution per run, hand audit of disagreements\nresults.json -> README tables, case viewer UI",
    bg=BG_GRAY,
    size=15,
)

# arrows
d.arrow([(260, 230), (310, 230)], start="q")
d.arrow([(260, 430), (310, 430)], start="llm", label="calls", label_at=(264, 400))
d.arrow([(590, 380), (700, 380)], start="rev", end="sb", label="run_python", label_at=(604, 354))
d.arrow(
    [(700, 440), (590, 440)],
    start="sb",
    end="rev",
    color=RED,
    dashed=True,
    label="stdout, errors",
    label_at=(604, 448),
)
d.arrow(
    [(1070, 235), (960, 235)],
    start="esc",
    end="sb",
    color=RED,
    dashed=True,
    label="attacks",
    label_at=(980, 209),
)
d.arrow([(460, 500), (460, 560)], end="sub", label="final message", label_at=(474, 516))
d.arrow([(460, 650), (460, 720)], start="sub", end="read", label="stated answer, script", label_at=(474, 670))
d.arrow([(590, 605), (780, 605), (780, 720)], start="sub", end="exe", label="script", label_at=(640, 579))
d.arrow([(900, 720), (900, 460)], start="exe", end="sb", label="fresh run", label_at=(914, 600))
d.arrow([(1070, 780), (960, 780)], start="lab", end="exe", label="compare", label_at=(980, 754))
d.arrow([(460, 840), (460, 900)], start="read", end="res", label="votes", label_at=(474, 854))
d.arrow([(830, 840), (830, 900)], start="exe", end="res", label="votes", label_at=(844, 854))

d.save(str(pathlib.Path(__file__).resolve().parent / "architecture.excalidraw"))
