"""The BMI: variables, grids, time, inputs, and the networks the wrapper refuses."""

from __future__ import annotations

import numpy as np
import pypsa
import pytest

import networks as N
from pypsa_bmi import Config, PypsaBmi, check_network

INPUTS = ("bus_electric_load__added_power", "generator__available_capacity_fraction", "line__capacity_fraction",
          "link__capacity_fraction")
WINDOW_OUTPUTS = ("generator__electric_power", "bus__unserved_power", "bus_electric_load__power",
                  "bus__marginal_price", "line__active_power_flow", "link__active_power_flow",
                  "storage__electric_power", "storage__state_of_charge", "network__transmission_power_loss")


@pytest.fixture
def storage(nets):
    m = PypsaBmi()
    m.initialize(str(nets("storage")))
    yield m
    m.finalize()


def test_names_units_and_grids(storage):
    m = storage
    assert m.get_input_var_names() == INPUTS
    out = m.get_output_var_names()
    assert set(WINDOW_OUTPUTS) <= set(out)
    assert m.get_var_units("bus__marginal_price") == "USD MWh-1"
    assert m.get_var_units("storage__state_of_charge") == "MWh"
    W = 24
    for name in INPUTS + WINDOW_OUTPUTS:
        g = m.get_var_grid(name)
        assert m.get_grid_type(g) == "uniform_rectilinear"
        assert m.get_grid_rank(g) == 2
        shape = m.get_grid_shape(g, np.empty(2, dtype=np.int32))
        kind = m._grids[g].kind
        assert tuple(shape) == (len(m.ids[kind]), W)
        assert m.get_grid_size(g) == shape.prod()
        assert m.get_var_nbytes(name) == 8 * shape.prod()
        assert m.get_grid_spacing(g, np.empty(2)).tolist() == [1.0, 1.0]
    assert m.get_grid_shape(m.get_var_grid("network__transmission_power_loss"), np.empty(2, int)).tolist() == [1, 24]


def test_points_grids_have_coordinates(nets):
    m = PypsaBmi()
    m.initialize(str(nets("meshed")))
    n = m.network
    g = m.get_var_grid("bus__nominal_voltage")
    assert m.get_grid_type(g) == "points"
    x = m.get_grid_x(g, np.empty(m.get_grid_size(g)))
    y = m.get_grid_y(g, np.empty(m.get_grid_size(g)))
    np.testing.assert_array_equal(x, n.buses.x.loc[m.object_ids(g)])
    np.testing.assert_array_equal(y, n.buses.y.loc[m.object_ids(g)])
    # A generator sits at its bus; a line at the midpoint of its buses.
    g = m.get_var_grid("generator__nominal_power")
    i = m.get_object_index("generator", "Frankfurt Gas")
    assert m.get_grid_x(g, np.empty(m.get_grid_size(g)))[i] == n.buses.at["Frankfurt", "x"]
    g = m.get_var_grid("line__nominal_apparent_power")
    line = m.object_ids(g)[0]
    b0, b1 = n.lines.loc[line, ["bus0", "bus1"]]
    assert m.get_grid_y(g, np.empty(m.get_grid_size(g)))[0] == pytest.approx(
        (n.buses.at[b0, "y"] + n.buses.at[b1, "y"]) / 2)
    # The wrapper's own load-shedding generators are not generators of the network's: they are unserved power.
    assert not any("load shedding" in i for i in m.ids["generator"])
    np.testing.assert_array_equal(m.get_value_ptr("generator__nominal_power"),
                                  n.generators.loc[m.ids["generator"], "p_nom"])


def test_time(storage):
    m = storage
    assert m.get_start_time() == 0.0
    assert m.get_time_step() == 24.0
    assert m.get_end_time() == 72.0
    assert m.get_time_units() == "h since 2015-01-01 00:00:00"
    assert m.window_snapshots()[0] == m.network.snapshots[0]
    # Outputs are NaN until a window is solved.
    assert np.isnan(m.get_value_ptr("generator__electric_power")).all()
    m.update()
    assert m.get_current_time() == 24.0
    assert np.isfinite(m.get_value_ptr("generator__electric_power")).all()
    m.update_until(72)
    assert m.get_current_time() == 72.0
    with pytest.raises(RuntimeError, match="over"):
        m.update()


def test_update_until_lands_on_windows(storage):
    with pytest.raises(ValueError, match="window"):
        storage.update_until(30)


def test_set_and_get(storage):
    m = storage
    W = 24
    v = np.arange(len(m.ids["bus"]) * W, dtype=float)
    m.set_value("bus_electric_load__added_power", v)
    np.testing.assert_array_equal(m.get_value("bus_electric_load__added_power", np.empty(v.size)), v)
    m.set_value_at_indices("bus_electric_load__added_power", np.array([0, 5]), np.array([-1.0, -2.0]))
    got = m.get_value_at_indices("bus_electric_load__added_power", np.empty(2), np.array([0, 5]))
    np.testing.assert_array_equal(got, [-1.0, -2.0])
    with pytest.raises(KeyError, match="isn't an input"):
        m.set_value("generator__electric_power", np.zeros(len(m.ids["generator"]) * W))
    with pytest.raises(KeyError):
        m.get_var_units("no_such__variable")
    # get_value_ptr is the live array: it sees the next window's values.
    ptr = m.get_value_ptr("generator__electric_power")
    m.update()
    assert np.isfinite(ptr).all()


def test_added_load_is_load(nets):
    """Added load reaches the network at its bus and hours, is in the bus load output, and is met."""
    m = PypsaBmi()
    m.initialize(str(nets("meshed")))
    W, i = 24, m.get_object_index("bus", "Frankfurt")
    m.update()
    before = m.get_value_ptr("bus_electric_load__power").reshape(-1, W)[i].copy()
    added = np.zeros((len(m.ids["bus"]), W))
    added[i] = np.linspace(10, 240, W)
    m2 = PypsaBmi()
    m2.initialize(str(nets("meshed")))
    m2.set_value("bus_electric_load__added_power", added)
    m2.update()
    after = m2.get_value_ptr("bus_electric_load__power").reshape(-1, W)[i]
    np.testing.assert_allclose(after - before, added[i], atol=1e-9)
    assert m2.balance["load"].sum() == pytest.approx(m.balance["load"].sum() + added.sum(), rel=1e-12)


def test_availability_caps_generators(nets):
    """generator__available_capacity_fraction multiplies p_max_pu: a generator never runs above
    fraction x p_max_pu x p_nom, and at zero it doesn't run."""
    m = PypsaBmi()
    m.initialize(str(nets("meshed")))
    n, W = m.network, 24
    frac = np.ones((len(m.ids["generator"]), W))
    gas = m.get_object_index("generator", "Frankfurt Gas")
    wind = m.get_object_index("generator", "Norway Wind")
    frac[gas] = 0.5
    frac[wind, :12] = 0.0
    m.set_value("generator__available_capacity_fraction", frac)
    m.update()
    p = m.get_value_ptr("generator__electric_power").reshape(-1, W)
    pmax = n.get_switchable_as_dense("Generator", "p_max_pu").iloc[:W]
    # The network's own p_max_pu is kept: the wrapper writes fraction x the original, never compounds.
    assert p[gas].max() <= 0.5 * n.generators.at["Frankfurt Gas", "p_nom"] + 1e-6
    assert np.abs(p[wind, :12]).max() <= 1e-9
    assert (p[wind, 12:] <= pmax["Norway Wind"].to_numpy()[12:] * n.generators.at["Norway Wind", "p_nom"] + 1e-6).all()
    m.set_value("generator__available_capacity_fraction", np.ones_like(frac))
    m.update()
    p2 = m.get_value_ptr("generator__electric_power").reshape(-1, W)
    assert p2[gas].max() > 0.5 * n.generators.at["Frankfurt Gas", "p_nom"]  # back to full capacity


def test_line_capacity_fraction_caps_flow(nets):
    m = PypsaBmi()
    m.initialize(str(nets("meshed")))
    n, W = m.network, 24
    m.update()
    flow = m.get_value_ptr("line__active_power_flow").reshape(-1, W)
    busiest = int(np.abs(flow).max(axis=1).argmax())
    m2 = PypsaBmi()
    m2.initialize(str(nets("meshed")))
    frac = np.ones((len(m2.ids["line"]), W))
    frac[busiest] = 0.1
    m2.set_value("line__capacity_fraction", frac)
    m2.update()
    flow2 = m2.get_value_ptr("line__active_power_flow").reshape(-1, W)[busiest]
    s_nom = n.lines.s_nom.iloc[busiest]
    assert np.abs(flow2).max() <= 0.1 * s_nom + 1e-6
    assert np.abs(flow[busiest]).max() > 0.1 * s_nom


@pytest.mark.parametrize("mode", ["repeat", "network"])
def test_lookahead_inputs(nets, mode):
    """Over the look-ahead the window's inputs are repeated, or the network's own values are used."""
    m = PypsaBmi()
    m.initialize(str(nets("meshed", lookahead_inputs=mode)))
    W, i = 24, m.get_object_index("bus", "London")
    added = np.zeros((len(m.ids["bus"]), W))
    added[i] = 77.0
    m.set_value("bus_electric_load__added_power", added)
    m.update()
    added_col = m.network.loads_t.p_set["London added load"]
    look = added_col.iloc[W:2 * W].to_numpy()
    np.testing.assert_allclose(look, 77.0 if mode == "repeat" else 0.0)


def test_inputs_persist_until_set(nets):
    m = PypsaBmi()
    m.initialize(str(nets("meshed")))
    W, i = 24, m.get_object_index("bus", "London")
    added = np.zeros((len(m.ids["bus"]), W))
    added[i] = 33.0
    m.set_value("bus_electric_load__added_power", added)
    m.update()
    m.update()
    np.testing.assert_allclose(m.network.loads_t.p_set["London added load"].iloc[W:2 * W], 33.0)


def test_bad_inputs_are_refused(storage):
    m = storage
    W = 24
    m.set_value("generator__available_capacity_fraction", np.full(len(m.ids["generator"]) * W, -0.1))
    with pytest.raises(ValueError, match="available_capacity_fraction"):
        m.update()


def test_network_file_alone_takes_defaults(nets, tmp_path):
    cfg = nets("meshed")
    nc = cfg.with_suffix(".nc")
    m = PypsaBmi()
    m.initialize(str(nc))
    assert (m.cfg.window_hours, m.cfg.lookahead_hours, m.cfg.solver) == (24, 24, "highs")
    assert m.cfg.load_shedding_cost == 10_000.0


def test_config_errors(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('network = "x.nc"\nwindow = 24\n')
    with pytest.raises(ValueError, match="unknown keys"):
        Config.load(p)
    p.write_text('window_hours = 24\n')
    with pytest.raises(ValueError, match="network"):
        Config.load(p)
    p.write_text('network = "x.nc"\nlookahead_inputs = "guess"\n')
    with pytest.raises(ValueError, match="lookahead_inputs"):
        Config.load(p)


def _refused(n: pypsa.Network, match: str, window_hours: int = 24):
    problems = check_network(n, window_hours)
    assert any(match in p for p in problems), problems


def test_networks_it_refuses():
    n = pypsa.examples.ac_dc_meshed()  # as shipped: a capacity expansion example
    _refused(n, "global constraints")
    _refused(n, "extendable")
    _refused(n, "whole number of 24-hour windows")
    n = pypsa.examples.storage_hvdc()
    _refused(n, "cyclic")
    _refused(n, "weightings")
    n = N.meshed(1)
    assert check_network(n, 24) == []
    n.links["efficiency"] = 0.95  # links that run both ways
    _refused(n, "make energy")
    n = pypsa.examples.model_energy()
    _refused(n, "Store")


def test_refusal_is_raised_on_initialize(tmp_path):
    n = pypsa.examples.ac_dc_meshed()
    nc = tmp_path / "x.nc"
    n.export_to_netcdf(nc)
    with pytest.raises(ValueError, match="can't be dispatched in rolling windows"):
        PypsaBmi().initialize(str(nc))


def test_window_that_cant_solve_says_so(tmp_path):
    """Load shedding covers too little supply, not too much: units that must stay on above the load (minimum
    up time from before the start) leave a window with no solution, and update() says which window."""
    n = N.committable(N.meshed(1))
    n.generators.loc[n.generators.committable, "up_time_before"] = 1
    cfg = N.write(n, tmp_path, "must-run")
    m = PypsaBmi()
    m.initialize(str(cfg))
    with pytest.raises(RuntimeError, match=r"window 0 \(2015-01-01 00:00:00 to .*\) didn't solve"):
        m.update()
