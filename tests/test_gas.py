"""Stores, multi-port links, link availability and the balance by carrier, on ac_dc_meshed with a gas sector in
PyPSA-USA's layout (networks.gas_sector): gas production drawn from a store, a pipeline, underground storage, heating
load, and gas plants as links that send their CO2 to a CO2 bus."""

from __future__ import annotations

import json

import networks as N
import numpy as np
import pytest
from compare import operating_cost
from conftest import BALANCE_TOL, run
from test_state import restored

from pypsa_bmi import PypsaBmi
from pypsa_bmi import state as ST
from pypsa_bmi.network import check_network


def start(cfg) -> PypsaBmi:
    m = PypsaBmi()
    m.initialize(str(cfg))
    return m


def rows(m: PypsaBmi, name: str, kind: str) -> dict[str, np.ndarray]:
    ids = m.ids[kind]
    return dict(zip(ids, m.get_value_ptr(name).reshape(len(ids), -1)))


def test_a_gas_sector_in_pypsa_usas_layout_is_accepted():
    n = N.gas_sector(N.meshed(1))
    assert check_network(n, 24) == []
    n.stores.loc["UK gas storage", "e_cyclic"] = True
    n.stores.loc["co2 atmosphere", "e_nom_extendable"] = True
    problems = "\n".join(check_network(n, 24))
    assert "cyclic stores" in problems and "UK gas storage" in problems
    assert "extendable Store" in problems and "co2 atmosphere" in problems
    n = N.gas_sector(N.meshed(1))
    n.links.loc["Frankfurt Gas", "p_min_pu"] = -1.0
    n.links.loc["Frankfurt Gas", "efficiency"] = 1.0
    problems = "\n".join(check_network(n, 24))
    assert "third port" in problems and "Frankfurt Gas" in problems


def test_every_carrier_balances_every_window(nets):
    m = start(nets("gas"))
    while m.get_current_time() < m.get_end_time():
        m.update()
        assert set(m.carrier_balance) == {"AC", "DC", "gas", "gas production", "gas storage", "co2"}
        for c, b in m.carrier_balance.items():
            scale = max(1.0, float(np.abs(b["load"]).max()), float(np.abs(b["links"]).max()))
            assert np.abs(b["residual"]).max() <= BALANCE_TOL * scale, c
        assert np.abs(m.store_balance["residual"]).max() <= BALANCE_TOL * N.GAS_STORAGE["e_nom"]
        assert abs(m.windows[-1]["residual"]) <= BALANCE_TOL * 1e5
    # the cold day draws on storage and still leaves electricity short; gas goes where it is worth most
    w = m.carrier_windows
    assert w[1]["gas storage"]["stores"] > w[0]["gas storage"]["stores"]     # what the storage gave, net
    assert w[1]["AC"]["unserved"] > w[0]["AC"]["unserved"]


def test_link_ports_follow_efficiency(nets):
    m = start(nets("gas"))
    m.update()
    n = m.network
    p0 = rows(m, "link_bus0__power", "link")
    p1 = rows(m, "link_bus1__power", "link")
    p2 = rows(m, "link_bus2__power", "link")
    c2 = rows(m, "link_bus2_carbon-dioxide__mass_flow_rate", "link")      # kg s-1
    for name in ("Frankfurt Gas", "Manchester Gas"):
        assert np.allclose(p1[name], -n.links.at[name, "efficiency"] * p0[name], atol=1e-6)
        assert np.isnan(p2[name]).all()                                     # CO2, not power
        assert np.allclose(c2[name] * 3.6, -N.CO2_PER_MWH_GAS * p0[name], atol=1e-6)   # kg s-1 x 3.6 = t/h
    assert np.allclose(p1["DE UK pipeline"], -N.GAS_PIPELINE_EFFICIENCY * p0["DE UK pipeline"], atol=1e-6)
    assert np.all(p2["DE UK pipeline"] == 0.0)
    assert np.isnan(c2["DE UK pipeline"]).all()
    # the CO2 the plants send is the CO2 bus's store charging
    co2 = m.carrier_balance["co2"]                                          # t/h
    assert np.allclose(co2["links"], -co2["stores"], atol=1e-6)
    assert co2["links"].sum() == pytest.approx(-(c2["Frankfurt Gas"] + c2["Manchester Gas"]).sum() * 3.6)


def test_stores_carry_across_windows(nets):
    """Every hour of the run, every store: e = (1 - standing loss) e before - p; the first hour starts from
    e_initial with no loss, as PyPSA's own; every later window starts from where the last one left off."""
    m, out = run(nets("gas"))
    n = m.network
    # the CO2 store's in kg and kg s-1, the others' in MWh and MW; all back in PyPSA's units here (t, t/h)
    co2 = np.isnan(out["store__energy"])
    assert (co2.any(axis=1) == (np.array(m.ids["store"]) == "co2 atmosphere")).all()
    e = np.where(co2, out["store_carbon-dioxide__mass"] / 1000, out["store__energy"])
    p = np.where(co2, out["store_carbon-dioxide__mass_flow_rate"] * 3.6, out["store__power"])
    sl = n.stores.loc[m.ids["store"], "standing_loss"].to_numpy(float)[:, None]
    want = np.empty_like(e)
    want[:, 0] = N.GAS_STORAGE["e_initial"] * (np.array(m.ids["store"]) == "UK gas storage") - p[:, 0]
    want[:, 1:] = (1 - sl) * e[:, :-1] - p[:, 1:]
    assert np.allclose(e, want, atol=1e-6, rtol=0)
    # the production stores keep count of the gas drawn
    for r in N.GAS_REGION:
        i = m.ids["store"].index(f"{r} gas production")
        j = m.ids["link"].index(f"{r} gas production")
        assert e[i, -1] == pytest.approx(-out["link_bus0__power"][j].sum(), rel=1e-9)


def test_rolling_never_beats_one_solve(nets):
    """Free gas at each window's start (a store not carried) would make the rolling run cheaper than one solve of
    the whole horizon: it never is."""
    mf, _ = run(nets("gas", window_hours=72, lookahead_hours=0))
    mr, _ = run(nets("gas", lookahead_hours=24))
    assert operating_cost(mr.network) >= operating_cost(mf.network) * (1 - 1e-9)


def test_link_availability_limits_the_link(nets):
    cfg = nets("gas")
    base = start(cfg)
    cut = start(cfg)
    j = cut.ids["link"].index("DE gas production")
    for m in (base, cut):
        m.update()
    frac = np.ones((len(cut.ids["link"]), 24))
    frac[j] = 0.5                                  # a freeze-off: half the region's production for the cold day
    cut.set_value("link__capacity_fraction", frac)
    base.update()
    cut.update()
    p_nom = N.GAS_PRODUCTION["DE"]
    assert rows(cut, "link_bus0__power", "link")["DE gas production"].max() <= 0.5 * p_nom + 1e-6
    assert rows(base, "link_bus0__power", "link")["DE gas production"].max() > 0.5 * p_nom
    short = {k: sum(m.carrier_windows[-1][c]["unserved"] for c in ("AC", "gas")) for k, m in (("base", base),
                                                                                              ("cut", cut))}
    assert short["cut"] > short["base"]
    bad = PypsaBmi()
    bad.initialize(str(cfg))
    bad.set_value("link__capacity_fraction", np.full(len(bad.ids["link"]) * 24, -1.0))
    with pytest.raises(ValueError, match="link__capacity_fraction"):
        bad.update()


def test_a_restart_carries_the_stores(nets):
    want, got = restored(nets("gas"), 1, 2)
    for v in want:
        for w, g in zip(want[v], got[v]):
            assert np.allclose(w, g, atol=1e-6, rtol=0, equal_nan=True), v

    def emptied(text):
        """Negative control: the gas storage emptied to its cushion in the saved hours."""
        x = json.loads(text)
        part = x["hours"]["Store.e"]
        a = ST.unpack(part["values"])
        a[:, part["columns"].index("UK gas storage")] = N.GAS_STORAGE["e_min_pu"] * N.GAS_STORAGE["e_nom"]
        part["values"] = ST.pack(a)
        return json.dumps(x)

    want, got = restored(nets("gas"), 1, 1, change=emptied)
    assert not all(np.allclose(w, g, atol=1e-3, equal_nan=True) for v in want for w, g in zip(want[v], got[v]))


def test_networks_without_stores_are_as_before(nets):
    """No store variables; the state fingerprint is 0.1's where there are no stores, so 0.1's states still load;
    and the carriers' balances add to the network-wide one."""
    import hashlib

    m = start(nets("meshed"))
    assert not [v for v in m.get_output_var_names() if v.startswith("store")]
    n, cfg = m.network, m.cfg
    old = {"snapshots": [str(n.snapshots[0]), len(n.snapshots)],
           "objects": {c: [str(x) for x in n.components[c].static.index]
                       for c in ("Bus", "Generator", "Line", "Link", "StorageUnit", "Load")},
           "config": [cfg.window_hours, cfg.lookahead_hours, cfg.solver, cfg.load_shedding_cost, cfg.lookahead_inputs,
                      cfg.transmission_losses, cfg.linearized_unit_commitment]}
    assert ST.fingerprint(n, cfg) == hashlib.sha256(json.dumps(old, sort_keys=True).encode()).hexdigest()
    m.update()
    total = sum(b["residual"] for b in m.carrier_balance.values())
    assert np.allclose(total, m.balance["residual"], atol=1e-6)
    assert set(m.carrier_balance) == {"AC", "DC"}
