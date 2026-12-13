"""Answer extraction and comparison.

Two comparators, each applied to two sources:

- ``official``: InfiAgent-DABench's own ``is_equal`` from ``eval_closed_form.py`` at the pinned
  commit: exact string equality, or both parse as floats and differ by less than 1e-6.
- ``tolerant``: case- and whitespace-insensitive strings; a number matches when it rounds to
  the label at the label's number of decimal places (so 0.2096 matches 0.21, 139.0 matches 139);
  comma-separated lists are compared element by element.

Sources: the answer the agent *states* in its final message (code blocks removed), and what
its final script *prints* when executed in the sandbox. Reading graders use the first, the
execution grader the second; both use the same extraction (DABench's regex) and comparators,
so a difference between them comes from the source, not from the comparison rule.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

ANSWER_RE = re.compile(r"@(\w+)\[(.*?)\]")
CODE_BLOCK_RE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_answers(text: str) -> dict[str, str]:
    """DABench's extraction: every ``@name[value]``; a later occurrence of a name wins."""
    return {m.group(1): m.group(2) for m in ANSWER_RE.finditer(text or "")}


def code_blocks(text: str) -> list[str]:
    return [m.group(1) for m in CODE_BLOCK_RE.finditer(text or "")]


def prose(text: str) -> str:
    """The message with fenced code removed, so ``print(f"@x[{v}]")`` in code is not read as an
    answer."""
    return CODE_BLOCK_RE.sub("", text or "")


def official_equal(response: str | None, label: str) -> bool:
    if response == label:
        return True
    try:
        return abs(float(response) - float(label)) < 1e-6  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False


def _num(s: str) -> float | None:
    t = s.strip().strip("'\"").replace(",", "").rstrip("%").strip()
    if t.lower() in {"nan", "inf", "-inf", "infinity"}:
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def _decimals(label: str) -> int:
    t = label.strip().strip("'\"").replace(",", "").rstrip("%")
    if "e" in t.lower() or "." not in t:
        return 0 if "e" not in t.lower() else 12
    return len(t.split(".", 1)[1])


def _norm_str(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().strip("'\"").strip()).lower()


def _scalar_tolerant(resp: str, label: str) -> bool:
    lv, rv = _num(label), _num(resp)
    if lv is not None and rv is not None:
        d = _decimals(label)
        if round(rv, d) == round(lv, d):
            return True
        return abs(rv - lv) <= 0.5 * 10 ** (-d) + 1e-9
    return _norm_str(resp) == _norm_str(label)


def tolerant_equal(response: str | None, label: str) -> bool:
    if response is None:
        return False
    if official_equal(response, label):
        return True
    lparts = [p for p in re.split(r"\s*,\s*", label.strip().strip("[]()")) if p != ""]
    rparts = [p for p in re.split(r"\s*,\s*", response.strip().strip("[]()")) if p != ""]
    if len(lparts) > 1 and len(lparts) == len(rparts):
        return all(_scalar_tolerant(r, lab) for r, lab in zip(rparts, lparts, strict=True))
    return _scalar_tolerant(response, label)


COMPARATORS = {"official": official_equal, "tolerant": tolerant_equal}


@dataclass
class Score:
    correct: bool
    per_answer: dict[str, bool]
    found: dict[str, str]

    def as_dict(self) -> dict:
        return {"correct": self.correct, "per_answer": self.per_answer, "found": self.found}


def score_answers(found: dict[str, str], expected: tuple[tuple[str, str], ...], comparator: str) -> Score:
    """A question is correct only if every expected sub-answer is (DABench 'accuracy by question')."""
    eq = COMPARATORS[comparator]
    per = {name: eq(found.get(name), label) for name, label in expected}
    return Score(bool(per) and all(per.values()), per, {k: found[k] for k in found if k in dict(expected)})
