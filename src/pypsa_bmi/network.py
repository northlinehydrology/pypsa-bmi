"""What a network must be for rolling-window dispatch, and where its objects are."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pypsa

# Components that may hold objects. Everything else (Process, GlobalConstraint, ...) is refused.
SUPPORTED = {"Bus", "Carrier", "Generator", "Load", "Line", "LineType", "Transformer", "TransformerType", "Link",
             "StorageUnit", "Store", "ShuntImpedance", "Shape", "SubNetwork"}

EXTENDABLE = (("Generator", "p_nom_extendable"), ("Line", "s_nom_extendable"),
              ("Transformer", "s_nom_extendable"), ("Link", "p_nom_extendable"),
              ("StorageUnit", "p_nom_extendable"), ("Store", "e_nom_extendable"))


def check_network(n: pypsa.Network, window_hours: int) -> list[str]:
    """Why ``n`` can't be dispatched in rolling windows of ``window_hours``; empty if it can.

    The wrapper changes nothing in the network to make it fit: each problem is for the study that builds the
    network to settle, so that what is dispatched is what was built.
    """
    problems = []
    for c in n.components:
        if c.name not in SUPPORTED and not c.static.empty:
            problems.append(f"{len(c.static)} {c.list_name} ({c.name} isn't supported in rolling windows)")
    if not n.global_constraints.empty:
        problems.append("global constraints apply to one solve, so each window would get the whole horizon's "
                        f"limit: {list(n.global_constraints.index)}")
    for comp, attr in EXTENDABLE:
        df = n.components[comp].static
        if attr in df and df[attr].any():
            problems.append(f"extendable {comp} capacities (no expansion inside a window; fix them, for example "
                            f"with n.optimize.fix_optimal_capacities()): {list(df.index[df[attr]][:5])}")
    su = n.storage_units
    if not su.empty and su.cyclic_state_of_charge.any():
        problems.append("cyclic storage would cycle within each window: "
                        f"{list(su.index[su.cyclic_state_of_charge][:5])}")
    st = n.stores
    if not st.empty:
        cyc = st.index[st.e_cyclic | st.get("e_cyclic_per_period", False)]
        if len(cyc):
            problems.append(f"cyclic stores would cycle within each window: {list(cyc[:5])}")
    if not n.links.empty:
        # p1 = -efficiency * p0 at every hour, so a link running backwards (p0 < 0) with efficiency < 1 puts out
        # more than it takes in: energy from nothing, which the balance would book as a negative loss.
        pmin = n.get_switchable_as_dense("Link", "p_min_pu").min()
        eff = n.get_switchable_as_dense("Link", "efficiency").min()
        bad = n.links.index[(pmin < 0) & (eff < 1)]
        if len(bad):
            problems.append("links that run both ways with efficiency < 1 make energy when they run backwards "
                            f"(model each direction as its own link): {list(bad[:5])}")
        # p2 = -efficiency2 * p0 likewise: run backwards, a gas plant would take its CO2 back from the CO2 bus
        k, extra = 2, pd.Series(False, index=n.links.index)
        while f"bus{k}" in n.links:
            used = n.links[f"bus{k}"].fillna("").astype(str) != ""
            ek = n.links.get(f"efficiency{k}", pd.Series(1.0, index=n.links.index)).fillna(1.0)
            extra |= used & (ek != 0)
            k += 1
        both = n.links.index[(pmin < 0) & extra]
        if len(both):
            problems.append("links that run both ways with a third port (bus2, ...) would run it backwards too "
                            f"(model each direction as its own link): {list(both[:5])}")
    if "sign" in n.loads and (n.loads.sign != -1).any():
        problems.append("loads with sign other than -1")
    if getattr(n, "_multi_invest", False) or len(getattr(n, "investment_periods", [])):
        problems.append("investment periods (a multi-period network)")
    if getattr(n, "has_scenarios", False):
        problems.append("scenarios (a stochastic network)")

    sns = n.snapshots
    if not isinstance(sns, pd.DatetimeIndex):
        problems.append(f"snapshots must be times, not {type(sns).__name__}")
    elif len(sns) > 1 and not (np.diff(sns.values) == np.timedelta64(1, "h")).all():
        problems.append("snapshots must be hourly and evenly spaced")
    w = n.snapshot_weightings
    if not np.allclose(w.to_numpy(dtype=float), 1.0):
        problems.append("snapshot weightings must all be 1 (one hour each)")
    if len(sns) % window_hours:
        problems.append(f"{len(sns)} snapshots aren't a whole number of {window_hours}-hour windows")
    return problems


def bus_xy(n: pypsa.Network, buses) -> np.ndarray:
    """(x, y) of each bus, as the network has them."""
    return n.buses.loc[list(buses), ["x", "y"]].to_numpy(dtype=float)


def point_xy(n: pypsa.Network, comp: str, names) -> np.ndarray:
    """(x, y) of each object: at its bus, or for a branch at the midpoint of its two buses."""
    df = n.components[comp].static.loc[list(names)]
    if "bus0" in df:
        return (bus_xy(n, df.bus0) + bus_xy(n, df.bus1)) / 2.0
    return bus_xy(n, df.bus)
