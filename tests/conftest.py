from __future__ import annotations

import sys
from pathlib import Path

import pytest

from dataexec import tasks as tasks_mod
from dataexec.tasks import Task

FIXTURES = Path(__file__).parent / "fixtures" / "tables"
tasks_mod._EXTRA_TABLES.append(FIXTURES)

macos_only = pytest.mark.skipif(sys.platform != "darwin", reason="MacSandbox needs sandbox-exec")


@pytest.fixture
def tables() -> Path:
    return FIXTURES


@pytest.fixture
def toy_task() -> Task:
    return Task(
        id=1,
        question="What is the mean fare?",
        constraints="Use pandas. Round to two decimals.",
        format="@mean_fare[value] rounded to two decimal places.",
        file_name="toy.csv",
        level="easy",
        concepts=("Summary Statistics",),
        expected=(("mean_fare", "30.10"),),
    )


GOOD = 'import pandas as pd\ndf = pd.read_csv("toy.csv")\nprint(f"@mean_fare[{df.Fare.mean():.2f}]")\n'
BUGGY = 'import pandas as pd\ndf = pd.read_csv("toy.csv")\nprint(f"@mean_fare[{df.fare.mean():.2f}]")\n'
