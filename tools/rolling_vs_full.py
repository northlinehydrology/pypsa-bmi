"""Rolling windows against one full-horizon solve, on the test networks: the table in docs/design.md.

    uv run python tools/rolling_vs_full.py

Builds the networks from PyPSA's public examples (tests/networks.py), runs each case both ways and prints a
Markdown table. A few seconds to a minute; HiGHS runs on one thread.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import networks as N  # noqa: E402
from compare import CASES, compare, table  # noqa: E402


def main() -> int:
    rows = []
    with tempfile.TemporaryDirectory(prefix="pypsa-bmi-rolling-", ignore_cleanup_errors=True) as tmp:
        nets = N.Networks(Path(tmp))
        for name, lookahead in CASES:
            hours = 24 * (7 if name.endswith("7") else 3)
            r = compare(nets(name, window_hours=hours, lookahead_hours=0), nets(name, lookahead_hours=lookahead))
            rows.append((name, r))
            print(f"{name} L={lookahead}: {r}", file=sys.stderr, flush=True)
    print(table(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
