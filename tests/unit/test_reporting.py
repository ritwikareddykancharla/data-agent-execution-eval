"""README rendering and UI export helpers (no results files needed)."""

import json
import math

import pytest
from bench.export_ui import finite
from bench.render_readme import _anon, ci, pp, render, table


def test_render_replaces_only_generated_blocks() -> None:
    text = "intro\n<!-- gen:spend -->\nold\n<!-- /gen:spend -->\noutro"
    res = {"spend": {"items": {"agent": 0.5}, "total_usd": 0.5}}
    out = render(text, res)
    assert out.startswith("intro\n<!-- gen:spend -->\n")
    assert out.endswith("<!-- /gen:spend -->\noutro")
    assert "old" not in out
    assert "$0.500" in out
    assert render(out, res) == out  # idempotent


def test_render_rejects_unknown_block() -> None:
    with pytest.raises(KeyError):
        render("<!-- gen:nope -->\n<!-- /gen:nope -->", {})


def test_formatting() -> None:
    assert ci({"mean": 0.5, "lo": 0.25, "hi": 0.75}) == "50.0% [25.0%, 75.0%]"
    assert pp({"diff": -0.1, "lo": -0.2, "hi": 0.0}) == "-10.0 pp [-20.0, +0.0]"
    t = table(["a", "b"], [[1, 2]], "lr")
    assert t.splitlines()[1] == "| --- | ---: |"


def test_finite_makes_strict_json() -> None:
    x = {"a": math.nan, "b": [1.0, math.inf], "c": {"d": 2}}
    s = json.dumps(finite(x), allow_nan=False)
    assert json.loads(s) == {"a": None, "b": [1.0, None], "c": {"d": 2}}


def test_temp_paths_are_anonymised() -> None:
    assert _anon("/var/folders/w8/abc123/T/dx-x/f") == "$TMPDIR/dx-x/f"
