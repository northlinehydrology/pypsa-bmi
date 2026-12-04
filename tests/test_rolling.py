"""Rolling windows against one full-horizon solve (docs/design.md, Rolling windows against one solve).

Where nothing links one hour to the next (no storage, no unit commitment, no ramp limits), rolling must match
the full solve exactly, whatever the look-ahead. Where something does, the rolling dispatch is a feasible point of
the full problem, so it can't cost less; the look-ahead closes the gap. Run with ``-s`` to see the table.
"""

from __future__ import annotations

import numpy as np
import pytest
from compare import CASES, compare, table
from conftest import run

HOURS = {"meshed7": 168, "storage7": 168, "committable": 72}


@pytest.fixture(scope="module")
def results(nets):
    out = {}
    for name, lookahead in CASES:
        out[(name, lookahead)] = compare(nets(name, window_hours=HOURS[name], lookahead_hours=0),
                                         nets(name, lookahead_hours=lookahead))
    print("\n" + table([(name, r) for (name, _), r in out.items()]))
    return out


@pytest.mark.parametrize("lookahead", [0, 24])
def test_no_coupling_matches_exactly(results, lookahead):
    r = results[("meshed7", lookahead)]
    assert abs(r["cost_gap"]) <= 1e-9
    assert r["gen_max_diff"] <= 1e-6
    assert r["price_max_diff"] <= 1e-6
    assert abs(r["unserved_roll"] - r["unserved_full"]) <= 1e-6
    assert r["unserved_full"] > 0  # the comparison covers hours that shed as well


def test_cost_check_is_the_objective(results):
    """The operating cost both sides are compared on is the full solve's own objective."""
    for r in results.values():
        assert r["cost_full"] == pytest.approx(r["objective_full"], rel=1e-9)


def test_storage_rolling_never_beats_full_and_lookahead_closes_the_gap(results):
    gaps = [results[("storage7", la)]["cost_gap"] for la in (0, 24, 48)]
    assert all(g >= -1e-9 for g in gaps)
    assert gaps[0] > gaps[1] >= gaps[2] - 1e-9
    assert gaps[0] > 0.1                # no look-ahead: storage can't carry energy past midnight
    assert gaps[1] < 1e-5
    # Without look-ahead, each window empties storage by its last hour; the full solve carries energy over.
    r0 = results[("storage7", 0)]
    assert r0["soc_window_end_roll"] <= 1e-6
    assert r0["soc_window_end_full"] > 100
    assert r0["unserved_roll"] > r0["unserved_full"]


def test_unit_commitment_rolling_never_beats_full(results):
    # HiGHS stops a MILP within a relative gap of 1e-4 (its default mip_rel_gap), so either side can be that far
    # from its optimum.
    for la in (0, 24):
        assert results[("committable", la)]["cost_gap"] >= -1e-4
    assert results[("committable", 0)]["cost_gap"] > 1e-4


def test_unit_status_carries_over_boundaries(nets):
    """Minimum up and down times and ramp limits hold across window boundaries, in the rolling dispatch joined
    up, because PyPSA reads the status and dispatch of the hours already solved."""
    m, _ = run(nets("committable", lookahead_hours=0))
    n = m.network
    uc = n.generators.index[n.generators.committable]
    status = n.generators_t.status[uc].to_numpy().round().astype(int)
    p = n.generators_t.p[uc].to_numpy()
    boundaries_crossed = 0
    for j, g in enumerate(uc):
        s = status[:, j]
        runs = np.split(s, np.nonzero(np.diff(s))[0] + 1)
        starts = np.cumsum([0] + [len(r) for r in runs[:-1]])
        for r, t0 in zip(runs, starts, strict=True):
            if t0 == 0 or t0 + len(r) == len(s):
                continue  # the first and last runs are cut by the horizon
            need = n.generators.at[g, "min_up_time" if r[0] else "min_down_time"]
            assert len(r) >= need, (g, t0, r)
            if t0 // 24 != (t0 + len(r) - 1) // 24:
                boundaries_crossed += 1
        on = (s[1:] == 1) & (s[:-1] == 1)
        ramp = np.abs(np.diff(p[:, j]))[on]
        assert (ramp <= 0.5 * n.generators.at[g, "p_nom"] + 1e-6).all()
    assert boundaries_crossed > 0, "no up or down run crossed a window boundary, so the test proves nothing"
