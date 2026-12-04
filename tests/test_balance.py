"""Every window's energy balance closes: generation + unserved = load + losses + storage charging, to solver
tolerance, in every hour kept. Each storage unit's own balance closes too."""

from __future__ import annotations

import numpy as np
import pytest
from conftest import BALANCE_TOL, run

from pypsa_bmi import PypsaBmi


def _check_window(m):
    b = m.balance
    scale = max(1.0, float(np.abs(b["load"]).max()))
    assert np.abs(b["residual"]).max() <= BALANCE_TOL * scale, b["residual"]
    # The terms are the outputs, summed: the balance reads nothing the outputs don't show.
    W = m.cfg.window_hours
    g = m.get_value_ptr("generator__electric_power").reshape(-1, W).sum(axis=0)
    u = m.get_value_ptr("bus__unserved_power").reshape(-1, W).sum(axis=0)
    load = m.get_value_ptr("bus_electric_load__power").reshape(-1, W).sum(axis=0)
    loss = m.get_value_ptr("network__transmission_power_loss")
    ch = (-m.get_value_ptr("storage__electric_power").reshape(-1, W).sum(axis=0)
          if "storage__electric_power" in m.get_output_var_names() else 0.0)
    np.testing.assert_allclose(g, b["generation"], atol=1e-9 * scale)
    np.testing.assert_allclose(u, b["unserved"], atol=1e-9 * scale)
    np.testing.assert_allclose(load, b["load"], atol=1e-9 * scale)
    np.testing.assert_allclose(loss, b["losses"], atol=1e-9 * scale)
    assert np.abs(g + u - load - loss - ch).max() <= BALANCE_TOL * scale
    if m.storage_balance:
        sb = m.storage_balance
        assert np.abs(sb["residual"]).max() <= BALANCE_TOL * max(1.0, float(np.abs(sb["end"]).max()))


@pytest.mark.parametrize("name,config", [
    ("meshed", {}),
    ("meshed", {"lookahead_hours": 0}),
    ("storage", {}),
    ("storage", {"lookahead_hours": 0}),
    ("storage", {"window_hours": 12, "lookahead_hours": 36}),
    ("lossy", {}),
    ("lossy", {"transmission_losses": 3}),
    ("committable", {}),
])
def test_balance_closes_every_window(nets, name, config):
    """With added load at every bus and derating on every generator, different each window."""
    rng = np.random.default_rng(7)
    m = PypsaBmi()
    m.initialize(str(nets(name, **config)))
    W = m.cfg.window_hours
    while m.get_current_time() < m.get_end_time():
        m.set_value("bus_electric_load__added_power", rng.uniform(0, 150, len(m.ids["bus"]) * W))
        m.set_value("generator__available_capacity_fraction", rng.uniform(0.7, 1.0, len(m.ids["generator"]) * W))
        m.update()
        _check_window(m)
    assert len(m.windows) == m.get_end_time() / W


def test_losses_are_counted(nets):
    """Lossy links and PyPSA's line loss approximation show up as losses, and the balance still closes."""
    m, _ = run(nets("lossy"))
    assert all(w["losses"] > 0 for w in m.windows)
    m2, _ = run(nets("lossy", transmission_losses=3))
    assert sum(w["losses"] for w in m2.windows) > sum(w["losses"] for w in m.windows)
    for w in m.windows + m2.windows:
        assert abs(w["residual"]) <= BALANCE_TOL * w["load"]


def test_storage_balance_across_boundaries(nets):
    """State of charge carries from one window into the next, losing the same standing loss in the boundary hour
    as in any other hour: each unit's start is the last window's end, and its own balance closes."""
    m = PypsaBmi()
    m.initialize(str(nets("storage")))
    ends = None
    carried = 0
    while m.get_current_time() < m.get_end_time():
        m.update()
        sb = m.storage_balance
        if ends is not None:
            np.testing.assert_allclose(sb["start"], ends, atol=1e-9)
            carried += (ends > 1).sum()
        ends = sb["end"].copy()
        assert np.abs(sb["residual"]).max() <= 1e-6 * max(1.0, sb["end"].max())
        assert (sb["standing_losses"] >= 0).all()
    assert carried > 0, "no storage carried energy over a boundary, so the test proves nothing"


def test_unserved_is_reported_and_bounded_by_load(nets):
    """Load beyond what the network can supply is shed, never hidden: unserved power at a bus is at most its
    load, and it is what fills the gap."""
    m = PypsaBmi()
    m.initialize(str(nets("meshed")))
    W = m.cfg.window_hours
    big = np.zeros((len(m.ids["bus"]), W))
    big[m.get_object_index("bus", "London")] = 50_000.0  # far beyond every generator together
    m.set_value("bus_electric_load__added_power", big)
    m.update()
    u = m.get_value_ptr("bus__unserved_power").reshape(-1, W)
    load = m.get_value_ptr("bus_electric_load__power").reshape(-1, W)
    assert u[m.get_object_index("bus", "London")].min() > 40_000
    assert (u <= load + 1e-6).all()
    assert (u >= -1e-9).all()
    assert abs(m.balance["residual"]).max() <= BALANCE_TOL * load.sum(axis=0).max()
    # The price there is the cost of shedding.
    price = m.get_value_ptr("bus__marginal_price").reshape(-1, W)[m.get_object_index("bus", "London")]
    np.testing.assert_allclose(price, m.cfg.load_shedding_cost, rtol=1e-6)
