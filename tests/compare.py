"""Rolling windows against one full-horizon solve of the same network.

The full-horizon solve is the wrapper itself with one window as long as the network (no look-ahead), so both
sides have the same load shedding, inputs and solver; only the windows differ.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pypsa
from conftest import run


def operating_cost(n: pypsa.Network) -> float:
    """What the dispatch costs over every snapshot, in the network's currency: marginal costs of generators
    (load shedding too), storage and links, and start-up and shut-down costs."""
    sns = n.snapshots
    cost = 0.0
    g = n.generators_t.p.reindex(index=sns, columns=n.generators.index).fillna(0.0)
    cost += float((n.get_switchable_as_dense("Generator", "marginal_cost", sns) * g).to_numpy().sum())
    for attr in ("start_up", "shut_down"):
        df = n.generators_t.get(attr)
        if df is not None and not df.empty:
            c = n.generators[f"{attr}_cost"].reindex(df.columns).fillna(0.0)
            cost += float((df.fillna(0.0) * c).to_numpy().sum())
    if not n.storage_units.empty:
        su = n.storage_units.index
        pd_ = n.storage_units_t.p_dispatch.reindex(index=sns, columns=su).fillna(0.0)
        cost += float((n.get_switchable_as_dense("StorageUnit", "marginal_cost", sns) * pd_).to_numpy().sum())
        soc = n.storage_units_t.state_of_charge.reindex(index=sns, columns=su).fillna(0.0)
        cost += float((n.get_switchable_as_dense("StorageUnit", "marginal_cost_storage", sns) * soc)
                      .to_numpy().sum())
        sp = n.storage_units_t.spill.reindex(index=sns, columns=su).fillna(0.0)
        cost += float((n.get_switchable_as_dense("StorageUnit", "spill_cost", sns) * sp).to_numpy().sum())
    if not n.links.empty:
        p0 = n.links_t.p0.reindex(index=sns, columns=n.links.index).fillna(0.0)
        cost += float((n.get_switchable_as_dense("Link", "marginal_cost", sns) * p0).to_numpy().sum())
    return cost


def compare(cfg_full: Path, cfg_roll: Path) -> dict:
    """Run both; return how far apart they are."""
    mf, full = run(cfg_full)
    mr, roll = run(cfg_roll)
    W = mr.cfg.window_hours
    T = int(mr.get_end_time())
    cf, cr = operating_cost(mf.network), operating_cost(mr.network)
    dg = np.abs(full["generator__electric_power"] - roll["generator__electric_power"])
    pf, pr = full["bus__marginal_price"], roll["bus__marginal_price"]
    both = np.isfinite(pf) & np.isfinite(pr)
    dp = np.where(both, np.abs(pf - pr), 0.0)
    out = {
        "hours": T,
        "window": W,
        "lookahead": mr.cfg.lookahead_hours,
        "cost_full": cf,
        "cost_roll": cr,
        "cost_gap": (cr - cf) / abs(cf),
        "objective_full": float(mf.network.objective),
        "unserved_full": float(full["bus__unserved_power"].sum()),
        "unserved_roll": float(roll["bus__unserved_power"].sum()),
        "gen_max_diff": float(dg.max()),
        "gen_hours_diff": int((dg.max(axis=0) > 1e-3).sum()),
        "gen_days_diff": sorted({int(h) // 24 + 1 for h in np.nonzero(dg.max(axis=0) > 1e-3)[0]}),
        "price_hours": int(both.any(axis=0).sum()),
        "price_max_diff": float(dp.max()),
        "price_hours_diff": int((dp.max(axis=0) > 1e-3).sum()),
        "balance_full": max(abs(w["residual"]) for w in mf.windows),
        "balance_roll": max(abs(w["residual"]) for w in mr.windows),
    }
    if "storage__state_of_charge" in full:
        sf, sr = full["storage__state_of_charge"], roll["storage__state_of_charge"]
        ends = np.arange(W - 1, T, W)
        out.update({
            "soc_max_diff": float(np.abs(sf - sr).max()),
            "soc_window_end_full": float(sf[:, ends].sum(axis=0).mean()),
            "soc_window_end_roll": float(sr[:, ends].sum(axis=0).mean()),
        })
    return out


CASES = (
    # name, look-ahead hours: the networks of the predictions (docs/design.md, Rolling windows against one solve)
    ("meshed7", 0), ("meshed7", 24),
    ("storage7", 0), ("storage7", 24), ("storage7", 48),
    ("committable", 0), ("committable", 24),
)


def table(rows: list[tuple[str, dict]]) -> str:
    head = ("| Network | Look-ahead (h) | Cost, full | Cost, rolling | Gap | Unserved full / rolling (MWh) | "
            "Hours with dispatch apart (> 0.001 MW) | Largest dispatch gap (MW) | Hours with prices apart | "
            "Mean storage at window end, full / rolling (MWh) |")
    lines = [head, "|---" * (head.count("|") - 1) + "|"]
    for name, r in rows:
        soc = (f"{r['soc_window_end_full']:,.0f} / {r['soc_window_end_roll']:,.0f}"
               if "soc_window_end_full" in r else "")
        prices = f"{r['price_hours_diff']} of {r['price_hours']}" if r["price_hours"] else "none (MILP)"
        lines.append(
            f"| {name} | {r['lookahead']} | {r['cost_full']:,.1f} | {r['cost_roll']:,.1f} | {r['cost_gap']:+.2e} | "
            f"{r['unserved_full']:,.1f} / {r['unserved_roll']:,.1f} | {r['gen_hours_diff']} of {r['hours']} | "
            f"{r['gen_max_diff']:,.3g} | {prices} | {soc} |")
    return "\n".join(lines)
