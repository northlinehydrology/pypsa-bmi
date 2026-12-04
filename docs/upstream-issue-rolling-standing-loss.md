# Draft issue for PyPSA: rolling horizon skips an hour of storage standing loss at each window boundary

Not filed. Found Dec 4, 2026 while building pypsa-bmi, on PyPSA 1.4.0.

## Summary

`n.optimize.optimize_with_rolling_horizon` carries a StorageUnit's state of charge from one window to the next by
setting `state_of_charge_initial` to the state of charge of the snapshot before the window
(`optimization/abstract.py`). But `define_storage_unit_constraints` (`optimization/constraints.py`) adds
`state_of_charge_initial` to the first snapshot's balance without the standing loss: the first snapshot is

    soc[0] = soc_initial + eff_store * p_store[0] * eh - p_dispatch[0] / eff_dispatch * eh + inflow[0] * eh - spill[0] * eh

while every later snapshot has `(1 - standing_loss) ** eh * soc[t-1]`. So at every window boundary the storage
skips one snapshot of standing loss, and the rolling dispatch differs from a single solve of the same snapshots
even with no other coupling. Energy in storage grows by `standing_loss x soc` at each boundary.

## To reproduce

`storage_hvdc` (standing loss 0.01 an hour), with the CO2 limit dropped, weightings 1, storage not cyclic and
capacities fixed at the example's own optimum, tiled to 72 hourly snapshots, with a backup generator at every bus
(10,000 a MWh) so every window solves. `n.optimize.optimize_with_rolling_horizon(horizon=48, overlap=24)`, then
each snapshot's state of charge checked against `0.99 x soc[t-1] + 0.9 x p_store - p_dispatch / 0.95 + inflow -
spill`: every snapshot matches except the first of each window after the first (snapshots 24 and 48), where the
state of charge is higher by exactly `0.01 x soc[t-1]`, 6.2 MWh on the largest unit at the first boundary and
44 MWh at the second. (Script: pypsa-bmi's `tests/networks.py` builds the network.)

## Possible fixes

- In `optimize_with_rolling_horizon`, set `state_of_charge_initial` to the carried state of charge times
  `(1 - standing_loss) ** eh` of the window's first snapshot (what pypsa-bmi does); the same for Stores'
  `e_initial` if `define_store_constraints` treats `e_initial` the same way (not checked).
- Or document that `state_of_charge_initial` is the state of charge after the first snapshot's standing loss.
