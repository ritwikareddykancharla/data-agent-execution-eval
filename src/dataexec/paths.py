"""Repository paths. ``DX_DATA`` overrides the data directory (used by the Docker image)."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.getenv("DX_DATA", ROOT / "data"))
RAW = DATA / "raw"
TABLES = RAW / "tables"
QUESTIONS = RAW / "da-dev-questions.jsonl"
LABELS = RAW / "da-dev-labels.jsonl"
BENCH = ROOT / "bench"
DATASET = BENCH / "dataset"
CHECKSUMS = DATASET / "checksums.json"
RESULTS = BENCH / "results"
RUNS = RESULTS / "runs"
TRACES = BENCH / "traces"
UI = ROOT / "ui"
