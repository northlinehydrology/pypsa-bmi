"""A driver's day: add a campus's hourly load at a bus, derate a plant, solve the day, book the energy.

    uv run python examples/daily.py

The network is PyPSA's public `storage_hvdc` example, made fit for rolling windows and tiled to three days
(tests/networks.py). Each day the driver:

- puts a campus of 120 MW, a little more by day [A], at bus "3";
- derates the largest gas unit to 80 % on day 2, as a hot reach might [A];
- solves the day (24 h kept, 24 h of look-ahead);
- prints the day's energy balance in MWh, which closes, and the campus bus's mean price.
"""

from __future__ import annotations

import sys
import tempfile
import warnings
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
warnings.filterwarnings("ignore")

import networks as N  # noqa: E402

from pypsa_bmi import PypsaBmi  # noqa: E402


def campus_load(hours: int) -> np.ndarray:
    """[A] 120 MW base with a daytime rise to 150 MW (cooling), hour by hour."""
    h = np.arange(hours) % 24
    return 120.0 + 30.0 * np.clip(np.sin((h - 6) / 12 * np.pi), 0.0, None)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pypsa-bmi-example-", ignore_cleanup_errors=True) as tmp:
        cfg = N.write(N.storage(3), Path(tmp), "storage_hvdc-3days")
        m = PypsaBmi()
        m.initialize(str(cfg))
        W = int(m.get_time_step())
        bus = m.get_object_index("bus", "3")
        gas = int(np.argmax([p if "Gas" in g else 0 for g, p in
                             zip(m.ids["generator"], m.get_value_ptr("generator__nominal_power"), strict=True)]))
        added = np.zeros((len(m.ids["bus"]), W))
        avail = np.ones((len(m.ids["generator"]), W))

        print("| Day | Generation | Unserved | Load | Losses | Storage charging | Residual | Price at bus 3 |")
        print("|---|---|---|---|---|---|---|---|")
        day = 0
        while m.get_current_time() < m.get_end_time():
            day += 1
            added[bus] = campus_load(W)
            avail[gas] = 0.8 if day == 2 else 1.0
            m.set_value("bus_electric_load__added_power", added)
            m.set_value("generator__available_capacity_fraction", avail)
            m.update()
            w = m.windows[-1]
            price = m.get_value_ptr("bus__marginal_price").reshape(-1, W)[bus].mean()
            print(f"| {day} | {w['generation']:,.0f} | {w['unserved']:,.0f} | {w['load']:,.0f} | {w['losses']:,.0f} "
                  f"| {w['storage_charging']:,.0f} | {w['residual']:.1e} | {price:,.2f} |")
        m.finalize()
    return 0


if __name__ == "__main__":
    sys.exit(main())
