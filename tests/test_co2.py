"""CO2 in its own variables, in SI units: at a CO2 bus PyPSA's values are t and t/h, so the power and energy
variables are NaN there and the carbon-dioxide variables hold them in kg and kg s-1 (and the price per kg). On a
small network with CO2 at every kind of link port (a gas plant's bus2, a sequestration link's bus0 and bus1) and two
CO2 stores (networks.co2_small)."""

from __future__ import annotations

import networks as N
import numpy as np
import pytest
from conftest import BALANCE_TOL

from pypsa_bmi import PypsaBmi
from pypsa_bmi.bmi import is_co2_carrier

W = 24


@pytest.fixture(scope="module")
def solved(nets):
    m = PypsaBmi()
    m.initialize(str(nets("co2")))
    m.update()
    yield m
    m.finalize()


def rows(m, name, kind):
    ids = m.ids[kind]
    return dict(zip(ids, m.get_value_ptr(name).reshape(len(ids), -1)))


def pypsa(m, comp, attr, cols):
    """PyPSA's own result over the window just solved (t, t/h, MW, MWh as PyPSA has it)."""
    sns = m.network.snapshots[:W]
    return m.network.components[comp].dynamic[attr].reindex(index=sns, columns=cols).to_numpy(float).T


def test_co2_carriers():
    assert all(is_co2_carrier(c) for c in ("co2", "CO2", "co2 stored", "co2 sequestered"))
    assert not any(is_co2_carrier(c) for c in ("AC", "gas", "co2emissions", "", "biogas co2"))


def test_the_carbon_variables_and_their_units(solved):
    m = solved
    units = {k: m.get_var_units(k) for k in m.get_output_var_names()}
    assert units["bus_carbon-dioxide__marginal_price"] == "USD kg-1"
    for k in (0, 1, 2):
        assert units[f"link_bus{k}_carbon-dioxide__mass_flow_rate"] == "kg s-1"
    assert units["store_carbon-dioxide__mass_flow_rate"] == "kg s-1"
    assert units["store_carbon-dioxide__mass"] == "kg"
    assert units["store_carbon-dioxide__mass_capacity"] == "kg"


def test_link_ports_at_co2_buses(solved):
    m = solved
    links = m.ids["link"]
    for k in (0, 1, 2):
        power = rows(m, f"link_bus{k}__power", "link")
        mass = rows(m, f"link_bus{k}_carbon-dioxide__mass_flow_rate", "link")
        t_h = dict(zip(links, pypsa(m, "Link", f"p{k}", links)))
        co2 = {0: {"co2 sequestration"}, 1: {"co2 sequestration"}, 2: {"gas plant"}}[k]
        for name in links:
            if name in co2:
                assert np.isnan(power[name]).all(), (k, name)
                np.testing.assert_allclose(mass[name], t_h[name] * 1000 / 3600, rtol=1e-12)
            else:
                assert np.isnan(mass[name]).all(), (k, name)
                assert np.isfinite(power[name]).all(), (k, name)
    plant = rows(m, "link_bus0__power", "link")["gas plant"]
    co2 = rows(m, "link_bus2_carbon-dioxide__mass_flow_rate", "link")["gas plant"]
    np.testing.assert_allclose(co2 * 3.6, -N.CO2_PLANT["efficiency2"] * plant, atol=1e-6)   # kg s-1 x 3.6 = t/h
    seq = rows(m, "link_bus0_carbon-dioxide__mass_flow_rate", "link")["co2 sequestration"]
    assert seq.max() > 0                                    # it ran, so the bus0 form is tested on real values
    nominal = dict(zip(links, m.get_value_ptr("link__nominal_power")))
    assert np.isnan(nominal["co2 sequestration"]) and nominal["gas plant"] == N.CO2_PLANT["p_nom"]


def test_stores_at_co2_buses(solved):
    m = solved
    st = m.ids["store"]
    assert set(st) == {"co2 atmosphere", "co2 stored"}
    for name in ("store__power", "store__energy", "store__energy_capacity"):
        assert np.isnan(m.get_value_ptr(name)).all(), name
    np.testing.assert_allclose(m.get_value_ptr("store_carbon-dioxide__mass").reshape(len(st), W),
                               pypsa(m, "Store", "e", st) * 1000, rtol=1e-12)
    np.testing.assert_allclose(m.get_value_ptr("store_carbon-dioxide__mass_flow_rate").reshape(len(st), W),
                               pypsa(m, "Store", "p", st) * 1000 / 3600, rtol=1e-12)
    np.testing.assert_allclose(m.get_value_ptr("store_carbon-dioxide__mass_capacity"),
                               m.network.stores.loc[st, "e_nom"].to_numpy(float) * 1000)
    # the CO2 the plant sends and the sequestration link moves is what the stores take, in kg s-1
    mass = rows(m, "store_carbon-dioxide__mass_flow_rate", "store")
    port = {k: rows(m, f"link_bus{k}_carbon-dioxide__mass_flow_rate", "link") for k in (0, 1, 2)}
    np.testing.assert_allclose(-mass["co2 atmosphere"],
                               -port[2]["gas plant"] - port[0]["co2 sequestration"], atol=1e-9)
    np.testing.assert_allclose(-mass["co2 stored"], -port[1]["co2 sequestration"], atol=1e-9)


def test_prices_at_co2_buses(solved):
    m = solved
    buses = m.ids["bus"]
    per_t = dict(zip(buses, pypsa(m, "Bus", "marginal_price", buses)))
    power = rows(m, "bus__marginal_price", "bus")
    mass = rows(m, "bus_carbon-dioxide__marginal_price", "bus")
    for b in buses:
        if b.startswith("co2"):
            assert np.isnan(power[b]).all()
            np.testing.assert_allclose(mass[b], per_t[b] / 1000, rtol=1e-12)
        else:
            assert np.isnan(mass[b]).all()
            np.testing.assert_allclose(power[b], per_t[b], rtol=1e-12)


def test_power_at_co2_buses_is_nan_and_the_balance_is_power_alone(solved):
    """Load and unserved power are NaN at CO2 buses. The losses are the plant's gas not turned into electricity,
    with no CO2 in them, and the network-wide balance (MW) closes from the outputs alone with CO2 left out."""
    m = solved
    for name in ("bus_load__power", "bus_load~unserved__power"):
        r = rows(m, name, "bus")
        assert all(np.isnan(r[b]).all() == b.startswith("co2") for b in m.ids["bus"]), name
    p0 = rows(m, "link_bus0__power", "link")["gas plant"]
    loss = m.get_value_ptr("network__power_loss")
    np.testing.assert_allclose(loss, (1 - N.CO2_PLANT["efficiency"]) * p0, atol=1e-6)
    g = np.nansum(m.get_value_ptr("generator__power").reshape(-1, W), axis=0)
    u = np.nansum(m.get_value_ptr("bus_load~unserved__power").reshape(-1, W), axis=0)
    load = np.nansum(m.get_value_ptr("bus_load__power").reshape(-1, W), axis=0)
    store = -np.nansum(m.get_value_ptr("store__power").reshape(-1, W), axis=0)
    assert np.abs(g + u - load - loss - store).max() <= BALANCE_TOL * N.CO2_LOAD * 10
    assert abs(m.windows[-1]["residual"]) <= BALANCE_TOL * N.CO2_LOAD * W
    for c, b in m.carrier_balance.items():                 # CO2 still balances, in t/h, by carrier
        assert np.abs(b["residual"]).max() <= BALANCE_TOL * 1e3, c


def test_added_load_at_a_co2_bus_is_refused(nets):
    m = PypsaBmi()
    m.initialize(str(nets("co2")))
    added = np.zeros((len(m.ids["bus"]), W))
    added[m.get_object_index("bus", "co2 atmosphere")] = 1.0
    m.set_value("bus_load~added__power", added)
    with pytest.raises(ValueError, match="CO2 bus"):
        m.update()


def test_networks_without_co2_have_no_carbon_variables(nets):
    m = PypsaBmi()
    m.initialize(str(nets("storage")))
    assert not [k for k in m.get_output_var_names() if "carbon-dioxide" in k]
