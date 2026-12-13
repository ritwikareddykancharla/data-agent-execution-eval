"""InfiAgent-DABench questions, labels and table previews."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .paths import LABELS, QUESTIONS, TABLES


@dataclass(frozen=True)
class Task:
    id: int
    question: str
    constraints: str
    format: str
    file_name: str
    level: str
    concepts: tuple[str, ...]
    expected: tuple[tuple[str, str], ...] = field(default=())  # (answer name, label value)

    @property
    def key(self) -> str:
        return f"dab-{self.id}"

    @property
    def answer_names(self) -> list[str]:
        return [n for n, _ in self.expected]


def load_tasks(questions: Path = QUESTIONS, labels: Path = LABELS) -> list[Task]:
    lab = {}
    for line in labels.read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            lab[d["id"]] = tuple((a[0], a[1]) for a in d["common_answers"])
    out = []
    for line in questions.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        out.append(
            Task(
                id=d["id"],
                question=d["question"],
                constraints=d.get("constraints", ""),
                format=d.get("format", ""),
                file_name=d["file_name"],
                level=d.get("level", ""),
                concepts=tuple(d.get("concepts", [])),
                expected=lab.get(d["id"], ()),
            )
        )
    return out


_EXTRA_TABLES: list[Path] = []  # tests register a fixture directory here


@lru_cache(maxsize=128)
def table_preview(file_name: str, tables: Path | None = None, rows: int = 5, max_chars: int = 2500) -> str:
    """Header, first rows and a row count, read with the csv module (not pandas) so that the
    preview does not decide dtypes or parsing for the agent."""
    path = (tables or TABLES) / file_name
    if not path.exists() and _EXTRA_TABLES:
        path = _EXTRA_TABLES[0] / file_name
    with open(path, newline="", encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f)
        lines = []
        n = 0
        for i, row in enumerate(reader):
            if i <= rows:
                lines.append(",".join(row))
            n = i
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[:max_chars] + " ...[cut]"
    return f"{text}\n({n} data rows)"
