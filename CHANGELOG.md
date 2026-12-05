# Changelog

## 0.1.2 (2026-12-05)

- `get_state()` and `set_state(text)`: the wrapper's state as one string (JSON, its float arrays to the bit), for
  restarts. It holds the window count, the hours before the next window that PyPSA reads (storage state of charge,
  unit status and dispatch, as many hours as the longest minimum up or down time) and the BMI variables as they
  stand, with a fingerprint of the network and config that refuses a state of another. A restored wrapper solves the
  next windows as the unbroken one does (`tests/test_state.py`, with storage and unit commitment, and negative
  controls: the storage emptied, the units off). Additive: nothing else changes.

## 0.1.1 (2026-12-04)

- License changed from MIT to BSD 3-Clause, to match the other Basin Ledger packages. No code changes.

## 0.1.0 (2026-12-04)

First version.

- `PypsaBmi`: a PyPSA 1.4 network under BMI 2.0 as a rolling-window dispatch component. Each `update()` solves the
  next window (24 hourly snapshots kept, 24 h of look-ahead, both configurable) with `n.optimize`, HiGHS by default.
- Inputs: added load at each bus, generator availability (multiplies `p_max_pu`), line capacity (multiplies
  `s_max_pu`), each as entity x hour arrays; the look-ahead repeats them or uses the network's own values.
- Outputs: generator power, bus unserved power, bus load, bus marginal price, line and link flow, storage power and
  state of charge, and the network's transmission losses, as entity x hour arrays; nominal capacities and voltage
  on points grids with each object's coordinates.
- A load-shedding generator at every bus, bounded by the bus's load, so a window that is short of supply solves;
  unserved energy is an output.
- Storage state of charge carries from window to window, losing the boundary hour's standing loss (PyPSA's own
  rolling horizon skips it, `docs/upstream-issue-rolling-standing-loss.md`). Unit status, and the dispatch ramp
  limits need, carry through PyPSA's own history of solved hours.
- Each window's energy balance (generation + unserved = load + losses + storage charging), and each storage unit's
  own, kept and tested to solver tolerance.
- Prices are NaN, not zero, in a mixed-integer window.
- Networks it can't dispatch in rolling windows are refused with the reasons (`check_network`): extendable
  capacities, global constraints, cyclic storage, lossy links run both ways, Stores, non-hourly snapshots.
- Tests on PyPSA's public example networks only (`ac_dc_meshed`, `storage_hvdc`), including rolling windows against
  one full-horizon solve; CSDMS's BMI conformance tests; CI on Linux, macOS and Windows; an example.
