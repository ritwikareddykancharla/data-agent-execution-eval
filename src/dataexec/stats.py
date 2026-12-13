"""Intervals and paired comparisons.

Each question is run k times. Accuracy intervals are cluster bootstrap intervals over
questions (resample questions with replacement, keep all k runs of each), so repeats of
the same question are not treated as independent evidence. Paired differences resample
the same questions for both arms.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

N_BOOT = 4000
SEED = 20261213


def wilson(successes: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def per_question_means(values: dict[str, Sequence[float]]) -> tuple[list[str], np.ndarray]:
    keys = sorted(values)
    return keys, np.array([float(np.mean(values[k])) for k in keys])


def cluster_ci(values: dict[str, Sequence[float]], alpha: float = 0.05) -> tuple[float, float, float]:
    """Mean over all runs, and a bootstrap interval resampling questions."""
    if not values:
        return (float("nan"),) * 3
    _, m = per_question_means(values)
    rng = np.random.default_rng(SEED)
    idx = rng.integers(0, len(m), size=(N_BOOT, len(m)))
    boots = m[idx].mean(axis=1)
    lo, hi = np.quantile(boots, [alpha / 2, 1 - alpha / 2])
    return float(m.mean()), float(lo), float(hi)


def paired_diff(
    a: dict[str, Sequence[float]], b: dict[str, Sequence[float]], alpha: float = 0.05
) -> dict[str, float]:
    """Mean of (a - b) over questions present in both, with a bootstrap interval and a
    two-sided bootstrap p-value for the null of no difference."""
    keys = sorted(set(a) & set(b))
    if not keys:
        return {"diff": float("nan"), "lo": float("nan"), "hi": float("nan"), "p": float("nan"), "n": 0}
    d = np.array([float(np.mean(a[k])) - float(np.mean(b[k])) for k in keys])
    rng = np.random.default_rng(SEED)
    idx = rng.integers(0, len(d), size=(N_BOOT, len(d)))
    boots = d[idx].mean(axis=1)
    lo, hi = np.quantile(boots, [alpha / 2, 1 - alpha / 2])
    p = 2 * min((boots <= 0).mean(), (boots >= 0).mean())
    return {
        "diff": float(d.mean()),
        "lo": float(lo),
        "hi": float(hi),
        "p": float(min(1.0, p)),
        "n": len(keys),
    }


def percentile(xs: Sequence[float], q: float) -> float:
    if not xs:
        return float("nan")
    return float(np.percentile(np.asarray(xs, dtype=float), q))


def ratio_ci(
    cost: dict[str, Sequence[float]], correct: dict[str, Sequence[float]], alpha: float = 0.05
) -> tuple[float, float, float]:
    """Cost per correct answer (total cost / total correct) with a question-level bootstrap."""
    keys = sorted(set(cost) & set(correct))
    c = np.array([float(np.sum(cost[k])) for k in keys])
    s = np.array([float(np.sum(correct[k])) for k in keys])
    point = c.sum() / s.sum() if s.sum() else float("inf")
    rng = np.random.default_rng(SEED)
    idx = rng.integers(0, len(keys), size=(N_BOOT, len(keys)))
    num, den = c[idx].sum(axis=1), s[idx].sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where(den > 0, num / np.maximum(den, 1e-12), np.inf)
    lo, hi = np.quantile(r, [alpha / 2, 1 - alpha / 2], method="inverted_cdf")  # no interpolation with inf
    return float(point), float(lo), float(hi)
