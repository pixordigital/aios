#!/usr/bin/env python3
"""Mypy ratchet: fail CI only when a file gains errors above its baseline.

mypy_baseline.json freezes the pre-existing error count per file. Counts
(not line numbers/messages) so ordinary line shifts from unrelated edits
don't false-positive; a file may shrink freely, never grow. Regenerate
intentionally after a deliberate cleanup:

    MYPYPATH=. mypy aios/ --ignore-missing-imports --explicit-package-bases \
        --namespace-packages --exclude aios/channels/voice.py \
        --exclude aios/api/voice.py > /tmp/mypy.txt
    python3 scripts/mypy_baseline_check.py --write /tmp/mypy.txt

Usage:
    python3 scripts/mypy_baseline_check.py [--write] <mypy-output-file>
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

BASELINE = Path(__file__).resolve().parent.parent / "mypy_baseline.json"
ERR = re.compile(r"^(.+?\.py):\d+(?::\d+)?: error:")


def counts(text: str) -> dict[str, int]:
    c: Counter[str] = Counter()
    for line in text.splitlines():
        m = ERR.match(line.strip())
        if m:
            c[m.group(1)] += 1
    return dict(sorted(c.items()))


def main(argv: list[str]) -> int:
    write = "--write" in argv
    args = [a for a in argv[1:] if not a.startswith("--")]
    if not args:
        print("usage: mypy_baseline_check.py [--write] <mypy-output-file>", file=sys.stderr)
        return 2
    text = Path(args[0]).read_text(errors="ignore")
    if "error:" not in text and "Success:" not in text:
        print("mypy emitted no summary (crashed?) — refusing to pass", file=sys.stderr)
        return 2
    cur = counts(text)
    if write:
        BASELINE.write_text(json.dumps(cur, indent=1, sort_keys=True) + "\n")
        print(f"wrote {BASELINE} ({sum(cur.values())} errors in {len(cur)} files)")
        return 0
    base = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
    bad = {p: (base.get(p, 0), n) for p, n in cur.items() if n > base.get(p, 0)}
    if bad:
        print("mypy ratchet: errors above baseline:")
        for p, (b, n) in sorted(bad.items()):
            print(f"  {p}: baseline {b} -> current {n}")
        return 1
    shrunk = {p: (base[p], cur.get(p, 0)) for p in base if cur.get(p, 0) < base[p]}
    if shrunk:
        print("mypy ratchet: errors shrank (regenerate baseline with --write to lock in):")
        for p, (b, n) in sorted(shrunk.items()):
            print(f"  {p}: {b} -> {n}")
    print(f"mypy ratchet: OK ({sum(cur.values())} errors, all within baseline)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
