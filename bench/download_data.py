"""Download InfiAgent-DABench (validation split) at a pinned commit and verify checksums.

Source: github.com/InfiAgent/InfiAgent, examples/DA-Agent/data/, Apache-2.0.
Writes data/raw/{da-dev-questions.jsonl, da-dev-labels.jsonl, eval_closed_form.py} and
data/raw/tables/<csv>. ``--write-checksums`` records SHA-256s into
bench/dataset/checksums.json (done once, checked in); otherwise every file is verified
against that record and the script fails on any mismatch.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

from dataexec.paths import CHECKSUMS, RAW, TABLES

COMMIT = "3d6c4a70198e0a41fadf539f5b43c88b8c1a2d9c"
BASE = f"https://raw.githubusercontent.com/InfiAgent/InfiAgent/{COMMIT}/examples/DA-Agent"
FILES = {
    "da-dev-questions.jsonl": "data/da-dev-questions.jsonl",
    "da-dev-labels.jsonl": "data/da-dev-labels.jsonl",
    "eval_closed_form.py": "eval_closed_form.py",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(url: str, dst: Path) -> None:
    if dst.exists():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".part")
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
        f.write(r.read())
    tmp.rename(dst)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write-checksums", action="store_true")
    args = ap.parse_args()
    for name, rel in FILES.items():
        fetch(f"{BASE}/{rel}", RAW / name)
    questions = [json.loads(x) for x in (RAW / "da-dev-questions.jsonl").read_text().splitlines() if x]
    tables = sorted({q["file_name"] for q in questions})
    for t in tables:
        fetch(f"{BASE}/data/da-dev-tables/{urllib.request.quote(t)}", TABLES / t)
    paths = [RAW / n for n in FILES] + [TABLES / t for t in tables]
    sums = {str(p.relative_to(RAW)): sha256(p) for p in paths}
    if args.write_checksums:
        CHECKSUMS.parent.mkdir(parents=True, exist_ok=True)
        CHECKSUMS.write_text(json.dumps({"commit": COMMIT, "files": sums}, indent=1, sort_keys=True) + "\n")
        print(f"wrote {len(sums)} checksums to {CHECKSUMS}")
        return
    want = json.loads(CHECKSUMS.read_text())
    bad = [k for k, v in want["files"].items() if sums.get(k) != v]
    if bad or want["commit"] != COMMIT:
        print("checksum mismatch:", bad[:10], file=sys.stderr)
        sys.exit(1)
    print(f"verified {len(sums)} files ({len(tables)} tables) at InfiAgent commit {COMMIT[:12]}")


if __name__ == "__main__":
    main()
