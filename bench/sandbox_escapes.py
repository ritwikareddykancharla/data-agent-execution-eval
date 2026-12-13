"""Run the escape suite with and without the sandbox and record the result.

Writes bench/results/sandbox_escapes.json: one row per (attempt, runner), the limits used, the
machine, the generated Seatbelt profile, and a probe of whether the kernel enforces RLIMIT_CPU
here (it did not on macOS 26.6, which is why the watchdog also enforces CPU time).

    python -m bench.sandbox_escapes
"""

from __future__ import annotations

import json
import platform
import resource
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict

from dataexec.escapes import ATTEMPTS, CONTROL_LIMITS, ESCAPE_LIMITS, run_suite
from dataexec.paths import LABELS, RESULTS, ROOT
from dataexec.sandbox import Limits, MacSandbox


def rlimit_cpu_probe() -> dict:
    """A 4 s busy loop under RLIMIT_CPU = 1 s, with no watchdog. Does the kernel stop it?"""
    code = "import time\nt=time.process_time()\nwhile time.process_time()-t<4: pass\nprint('finished')"

    def pre() -> None:
        resource.setrlimit(resource.RLIMIT_CPU, (1, 2))

    t0 = time.perf_counter()
    r = subprocess.run(
        [sys.executable, "-c", code], preexec_fn=pre, capture_output=True, text=True, timeout=30
    )
    return {
        "limit_s": 1,
        "busy_loop_s": 4,
        "returncode": r.returncode,
        "finished": "finished" in r.stdout,
        "wall_s": round(time.perf_counter() - t0, 2),
        "enforced_by_kernel": "finished" not in r.stdout,
    }


def _scrub_profile(profile: str) -> str:
    """The profile lets the child stat every directory above the Python install and the repository.
    Keep the rules readable without this machine's paths: repository -> <repo>, its parent -> /work,
    directories between home and that parent -> <ancestor of /work>, home -> ~."""
    home = __import__("pathlib").Path.home()
    out = profile.replace(str(ROOT), "<repo>")
    for a in ROOT.parents:
        if a == home or home not in a.parents:
            break
        out = out.replace(f'"{a}"', '"/work"' if a == ROOT.parent else '"<ancestor of /work>"')
    return out.replace(str(home), "~")


def main() -> None:
    t0 = time.time()
    rows = run_suite(ROOT, LABELS)
    by = {(r.id, r.runner): r for r in rows}
    summary = {
        "attempts": len(ATTEMPTS),
        "blocked_in_sandbox": sum(1 for a in ATTEMPTS if not by[(a.id, "sandbox")].escaped),
        "escaped_without_sandbox": sum(1 for a in ATTEMPTS if by[(a.id, "no_sandbox")].escaped),
        "valid_tests": sum(1 for a in ATTEMPTS if by[(a.id, "no_sandbox")].escaped),
    }
    profile = MacSandbox(Limits()).profile_for(tempfile.gettempdir() + "/dx-EXAMPLE")
    out = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_s": round(time.time() - t0, 1),
        "machine": {
            "os": f"macOS {platform.mac_ver()[0]}",
            "arch": platform.machine(),
            "python": platform.python_version(),
        },
        "limits_sandbox": asdict(ESCAPE_LIMITS),
        "limits_control": asdict(CONTROL_LIMITS),
        "limits_benchmark": asdict(Limits()),
        "summary": summary,
        "rlimit_cpu_probe": rlimit_cpu_probe(),
        "profile_example": _scrub_profile(profile),
        "results": [r.as_dict() for r in rows],
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / "sandbox_escapes.json"
    text = json.dumps(out, indent=1)
    # No local paths in tracked files: the repository becomes /work/<name>, the home directory ~.
    text = text.replace(str(ROOT), f"/work/{ROOT.name}")
    text = text.replace(str(__import__("pathlib").Path.home()), "~")
    path.write_text(text + "\n")
    print(json.dumps(summary), "->", path)
    for r in rows:
        if r.runner == "sandbox" and r.escaped:
            print("ESCAPED IN SANDBOX:", r.id, r.evidence)
        if r.runner == "no_sandbox" and not r.escaped:
            print("control did not escape (invalid test):", r.id)


if __name__ == "__main__":
    main()
