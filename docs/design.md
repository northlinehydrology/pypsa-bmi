# pypsa-bmi design

Dec 4, 2026. PyPSA 1.4.0, linopy 0.10.1, HiGHS 1.16 (highspy 1.16.1).

## Goal

Run a PyPSA network under outside control, one window of hours at a time. A driver sets the window's added load
and availability, the wrapper solves the window, and the driver reads the dispatch, the unserved energy and the
prices. It is coupled through BMI 2.0 (CSDMS) to models that step a day at a time, such as the water models in
[Basin Ledger](https://github.com/northlinehydrology/basinledger).

The wrapper is faithful: it solves the network it is given, as PyPSA builds the problem, and changes nothing in it
except the inputs it is set and the objects it adds (load shedding and added load, named so). It knows nothing
about water.

Decisions behind the design (Andrew, Dec 4, 2026, taking the defaults of the Basin Ledger power design note):

- **A rolling-window dispatch component.** PyPSA optimizes a set of hours at once; it doesn't step. Each `update()`
  solves the next window with `n.optimize(snapshots=...)` and keeps its first hours.
- **Window variables are entity x hour arrays** on rank-2 grids, not hourly steps. Hourly steps would need the
  window's inputs before its first hour anyway.
- **24 hourly snapshots kept, 24 h of look-ahead**, both configurable.
- **HiGHS** by default, the open solver PyPSA installs with.
- **The network is built elsewhere,** the way a SWAT+ or MODFLOW 6 model is: for a basin study with PyPSA-USA's
  workflow. The wrapper refuses a network it can't dispatch in rolling windows and says why, rather than changing
  it.

## One window

```
time t (h)        t                t+W              t+W+L
                  |---- kept ------|--- look-ahead --|
inputs            set by the driver | repeated [A], or the network's own
solved            n.optimize(snapshots[t : t+W+L])
outputs           the kept hours    | discarded (solved again by the next window)
carried           storage state of charge at t+W-1 -> state_of_charge_initial of the next window
                  unit status and dispatch at t+W-1 -> read by PyPSA for the next window's
                  minimum up/down times and ramp limits
```

- The look-ahead is cut at the network's last snapshot. The last window has none, as a full-horizon solve has
  none past its end.
- The look-ahead sees the network's own series (load, renewable availability) exactly: perfect foresight of the
  network's own data. Only the inputs set through the BMI are assumed for it (`lookahead_inputs`).
- Inputs hold until set again.
- Outputs are NaN until the first window is solved.

### Load shedding

Every bus gets a generator, carrier `load shedding`, named `<bus> load shedding`, at `load_shedding_cost`
(10,000 a MWh by default [A], in the network's currency). Each window its capacity is set to the bus's load in each
hour (the network's own and the added), so shedding can never exceed the load: unserved power is load not served.
It is the output `bus_load~unserved__power`, never folded into generation. In an hour that sheds, the bus's marginal
price is the shedding cost.

Shedding makes a window solvable whenever supply falls short. It doesn't help when supply can't be turned down:
generators that must run above the load (`p_min_pu`, a fixed `p_set`, a unit that has to stay on for its minimum
up time). Such a window has no solution, and `update()` raises an error naming the window.

### Storage across windows

PyPSA adds `state_of_charge_initial` to the first hour's storage balance without that hour's standing loss
(`define_storage_unit_constraints`: the first hour has `soc = soc_initial + ...`, every later hour
`soc = (1 - standing_loss) * soc_previous + ...`). PyPSA's own `optimize_with_rolling_horizon` passes the last
hour's state of charge in whole, so at each window boundary the storage skips one hour of standing loss: it gains
`standing_loss x state of charge` from nothing. On `storage_hvdc` (1 % an hour) that was 6 to 44 MWh a boundary.

The wrapper passes the carried state of charge in after the boundary hour's standing loss. The boundary hour then
loses what the same hour of a full-horizon solve does, and each unit's own balance closes over every window
(`tests/test_balance.py`). The first window starts from the network's own `state_of_charge_initial`, which in PyPSA
loses nothing in the first hour. A note for PyPSA is drafted in `docs/upstream-issue-rolling-standing-loss.md`.

### Stores across windows

A store (PyPSA's `Store`: an energy level `e` on a bus, `p` positive giving to the bus) carries the same way. PyPSA's
first hour is `e = e_initial - p` with no standing loss on `e_initial` (`define_store_constraints`), every later
hour `e = (1 - standing_loss) e_before - p`; the wrapper passes the last kept hour's `e` in after the boundary
hour's loss, so a store's level follows that rule over every hour of the run, across the boundaries
(`tests/test_gas.py`). A store's own balance closes each window (`m.store_balance`, MWh):

    start = end + drawn + standing losses

PyPSA-USA uses stores for gas production (a store that keeps count of the gas drawn, `e` from `-e_nom` to 0),
underground gas storage and line pack, CO2, and imports and exports. Cyclic stores are refused, as cyclic storage
is, and so are extendable ones; a study sets them non-cyclic and fixes their size.

### Unit commitment

PyPSA 1.4 reads the commitment status and the dispatch of the hours already solved to set the next window's
minimum up and down times and ramp limits (`_status_history`, `_dispatch_before`). Since the wrapper solves the
windows in order on one network, the status carries without the wrapper setting `up_time_before` or
`down_time_before`. A test checks the joined dispatch keeps minimum up and down times and ramp limits across the
boundaries.

A window with committable units is a mixed-integer problem with no duals, and PyPSA writes zero prices for it. The
wrapper reports NaN instead. `linearized_unit_commitment = true` relaxes the commitment to an LP, which has prices.

## The energy balance

Every window, network-wide, in every hour kept:

    generation + unserved = load + losses + storage charging

| Term | What it is | Output it sums |
|---|---|---|
| generation | every generator's `p` x `sign` | `generator__power` |
| unserved | the load-shedding generators | `bus_load~unserved__power` |
| load | every load's `p`: the network's own and the added | `bus_load__power` |
| losses | every branch's ports summed, `p0 + p1 (+ p2 ...)`, for lines, transformers and links | `network__power_loss` |
| storage charging | minus every storage unit's `p` (`p_store - p_dispatch`) | `storage-unit__power` |

It is PyPSA's nodal balance summed over all buses, so it closes to solver tolerance when the wrapper reads the right
terms for the right hours; any residual means it doesn't. `m.balance` holds the last window's terms by hour (MW)
and `m.windows` each window's in MWh with the residual. On the test networks the largest residual is 2e-11 MWh a
window.

Losses are zero on lines in PyPSA's linear power flow unless `transmission_losses` is set (its piecewise-linear
loss approximation). Links lose `1 - efficiency` of what they carry. A link that runs both ways (`p_min_pu < 0`)
with efficiency below 1 puts out more than it takes in when it runs backwards, since PyPSA sets
`p1 = -efficiency x p0` for either sign: energy from nothing. The wrapper refuses such a network; each direction
should be its own link.

The network-wide balance adds what stores give their buses (`store_charging`, minus `p`) where there are stores.
It leaves out CO2 buses and everything at them, CO2 ports of links included, so it is in MW throughout: MW of gas and
of electricity, whose link "losses" include each conversion. It still closes, being the sum of the other buses'
balances. `network__power_loss` leaves the CO2 ports out the same way. The CO2 is in the carbon-dioxide variables
(kg, kg s-1) and in the CO2 carrier's balance below (t/h). The balance at each carrier's buses is the one to read:

    generation + unserved + storage + stores + links = load + line losses

in the carrier's own units (`m.carrier_balance`, MW by hour; `m.carrier_windows`, each window's MWh). `links` is
what links put into the carrier's buses less what they take out, every port counted (`p0`, `p1`, `p2`, ...): a gas
plant takes from gas and puts into electricity and CO2; a pipeline loses its `1 - efficiency` within gas. On the gas
test network every carrier closes to 2e-12 MW.

Each storage unit's own balance closes too (`m.storage_balance`, MWh over the window):

    start + stored + inflow = end + drawn + standing losses + spill

with stored = `efficiency_store x p_store`, drawn = `p_dispatch / efficiency_dispatch`, and standing losses
`standing_loss x` the state of charge of the hour before.

## Variables

Each kind of object has a window grid, uniform rectilinear of rank 2 and shape (objects, `window_hours`), spacing
1 and 1 h, origin 0; and a points grid with each object's coordinates. The objects are in the network's order on
both, so the window grid's row `i` is the points grid's node `i`. `object_ids(grid)` gives the names and
`get_object_index(kind, name)` an object's row. Values are flattened row by row: all hours of the first object,
then the next. Kinds with no objects get no grids and no variables.

| Variable | Direction | Units | Grid |
|---|---|---|---|
| `bus_load~added__power` | in | MW | bus x hour: load added to the network's own at the bus (a campus) |
| `generator__available_capacity_fraction` | in | 1 | generator x hour: multiplies the generator's `p_max_pu` (derating); 1 until set |
| `line__capacity_fraction` | in | 1 | line x hour: multiplies the line's `s_max_pu`; 1 until set |
| `generator__power` | out | MW | generator x hour |
| `bus_load~unserved__power` | out | MW | bus x hour |
| `bus_load__power` | out | MW | bus x hour: the network's own load and the added |
| `bus__marginal_price` | out | currency MWh-1 | bus x hour; NaN in a mixed-integer window |
| `line__active_power` | out | MW | line x hour: `p0`, into the line at `bus0` |
| `link_bus0__power` | out | MW | link x hour: `p0`, into the link at `bus0` |
| `storage-unit__power` | out | MW | storage x hour: `p`, positive discharging |
| `storage-unit__energy` | out | MWh | storage x hour: at the end of each hour |
| `network__power_loss` | out | MW | 1 x hour: lines, transformers and links |
| `bus__nominal_voltage` | out | kV | bus points |
| `generator__nominal_power` | out | MW | generator points |
| `line__nominal_apparent_power` | out | MVA | line points (at the midpoint of its buses) |
| `link__nominal_power` | out | MW | link points (at the midpoint) |
| `storage-unit__nominal_power`, `storage-unit__energy_capacity` | out | MW, MWh | storage points |

`storage-unit` is PyPSA's StorageUnit. Stores, the link ports past `bus0`, link availability and the
carbon-dioxide variables are in the README's table; [standard-names.md](standard-names.md) lists every name. Generators and storage sit at their bus's coordinates; `get_grid_x` and
`get_grid_y` give the network's own `x` and `y` (often longitude and latitude). Time is hours since the first
snapshot (`h since <first snapshot>`).

## Config

A TOML file, or the network file (`.nc`) alone with every default.

```toml
network = "basin.nc"            # relative to this file
window_hours = 24               # kept per update
lookahead_hours = 24            # solved and discarded
solver = "highs"
load_shedding_cost = 10000.0    # [A] in the network's currency per MWh
currency = "USD"                # the units of bus__marginal_price; the wrapper can't tell it from the network
lookahead_inputs = "repeat"     # [A] or "network"
transmission_losses = 0         # PyPSA's line loss tangents; 0 is lossless
linearized_unit_commitment = false

[solver_options]                # passed to the solver as they are
threads = 1
```

## What a network must be

`check_network(n, window_hours)` lists why a network can't be dispatched; `initialize` raises with the list. Each
is for the study that builds the network to settle:

| Refused | Why |
|---|---|
| extendable capacities | no expansion inside a window (fix them, for example `n.optimize.fix_optimal_capacities()`) |
| global constraints | a CO2 or other cap over the horizon would apply in full to every window |
| cyclic storage | the cycle would close within each window |
| links both ways with efficiency below 1 | they make energy running backwards |
| links both ways with a third port (`bus2`, ...) | the port would run backwards too (a gas plant taking its CO2 back) |
| cyclic or extendable stores | the cycle would close within each window; no expansion inside a window |
| processes and other components beyond buses, generators, loads, lines, transformers, links, storage units and stores | not handled |
| snapshots not hourly, weightings not 1, investment periods, scenarios | one snapshot is one hour of one future |
| a horizon not a whole number of windows | every update keeps the same number of hours |

## Rolling windows against one solve

Before building, the expected differences between rolling windows and one full-horizon solve of the same network
were written down (Dec 4):

1. **No storage, no unit commitment, no ramp limits:** every hour is its own problem, so rolling equals the full
   solve: cost to solver tolerance, dispatch where marginal costs are distinct, prices; whatever the look-ahead.
2. **Storage:** the rolling dispatch is a feasible point of the full problem, so it can't cost less. With no
   look-ahead each window empties storage by its last hour, and the gap is largest; 24 h of look-ahead shrinks it
   toward zero. Dispatch and prices differ mainly where storage is marginal; unserved energy is no lower.
3. **Unit commitment and ramp limits:** as storage, rolling never cheaper; status carried across boundaries.
4. **The energy balance** closes every window both ways, to solver tolerance.

The full solve is the wrapper itself with one window as long as the network and no look-ahead, so both sides have
the same load shedding and solver (`tests/compare.py`). The networks are PyPSA's examples, fixed and tiled to days
(`tests/networks.py`). `uv run python tools/rolling_vs_full.py` prints this table; `tests/test_rolling.py` holds
it.

| Network | Look-ahead (h) | Cost, full | Cost, rolling | Gap | Unserved full / rolling (MWh) | Hours with dispatch apart (> 0.001 MW) | Largest dispatch gap (MW) | Hours with prices apart | Mean storage at window end, full / rolling (MWh) |
|---|---|---|---|---|---|---|---|---|---|
| ac_dc_meshed, 7 days | 0 | 77,362,914.5 | 77,362,914.5 | 0 | 7,523.5 / 7,523.5 | 0 of 168 | 9e-13 | 0 of 168 | |
| ac_dc_meshed, 7 days | 24 | 77,362,914.5 | 77,362,914.5 | 0 | 7,523.5 / 7,523.5 | 0 of 168 | 9e-13 | 0 of 168 | |
| storage_hvdc, 7 days | 0 | 47,817,602.4 | 131,530,772.8 | +1.75 | 4,588.0 / 12,965.5 | 53 of 168 | 833 | 99 of 168 | 1,685 / 0 |
| storage_hvdc, 7 days | 24 | 47,817,602.4 | 47,817,645.2 | +9.0e-07 | 4,588.0 / 4,588.0 | 3 of 168 | 57.7 | 35 of 168 | 1,685 / 1,677 |
| storage_hvdc, 7 days | 48 | 47,817,602.4 | 47,817,602.4 | 0 | 4,588.0 / 4,588.0 | 0 of 168 | 9e-12 | 29 of 168 | 1,685 / 1,685 |
| ac_dc_meshed with unit commitment, 3 days | 0 | 318,745,608.4 | 319,062,568.3 | +9.9e-04 | 31,790.3 / 31,821.5 | 9 of 72 | 2,115 | none (MILP) | |
| ac_dc_meshed with unit commitment, 3 days | 24 | 318,745,608.4 | 318,745,608.4 | 0 | 31,790.3 / 31,790.3 | 0 of 72 | 1e-11 | none (MILP) | |

Costs are in the examples' own currency units. The examples' capacities were fixed at their optimum for their
original 10 or 12 hours, so the tiled days with more load or less wind shed.

**Against the predictions:**

1. Held exactly. Dispatch and prices match to 1e-12 too: the degeneracy expected from free links and equal paths
   didn't show on this network.
2. Held in sign and order. The size of the no-look-ahead gap was not foreseen: 175 % more cost and nearly three
   times the unserved energy. `storage_hvdc`'s largest unit holds about 4,900 MWh and carries wind across days;
   cut at midnight, the calm days shed what it would have carried. With 24 h the gap is 9e-7, in 3 hours on days 5
   and 6. With 48 h cost and dispatch match the full solve exactly, but prices still differ in 29 hours, by up to
   2.2: where storage is marginal, the duals are not unique (degenerate), so price differences alone don't mean
   different dispatch. The prediction that the last day would match best was not borne out without look-ahead:
   the differences are spread over every day.
3. Held: 0.1 % without look-ahead, exact with 24 h, so the status carried over the boundaries is the full solve's.
4. Held: the largest residual is 2e-11 MWh a window.

Not predicted: PyPSA's rolling-horizon storage carry gives back an hour of standing loss at each boundary (above,
Storage across windows). The storage balance test found it.

For a study: 24 h of look-ahead is enough on these networks, but storage with more hours than the look-ahead, or
long calm spells, need more. Compare the study's own network both ways before trusting a look-ahead.

## Restarts: get_state and set_state (Dec 5, 2026)

A driver that saves and restarts a coupled run (Basin Ledger) needs the wrapper's state without reaching into it.
`get_state()` returns one string, after the CSDMS proposal for BMI's get_state/set_state (bmi PR #112): JSON, its
float arrays as their bytes (base64), so it loads to the bit (`state.py`). It holds:

- the window count;
- for the hours before the next window that PyPSA reads, the network's own results there: each storage unit's state
  of charge (the next window starts from the last hour's), each generator's and link's commitment status and
  dispatch (minimum up and down times, ramp limits), over the longest minimum up or down time plus one hour;
- every BMI variable as it stands (inputs hold until set again; outputs are the last window's);
- a fingerprint of the network's objects and snapshots and the config's dispatch settings.

`set_state(text)` on a wrapper just initialized on the same network and config writes those hours into the network
(the rest of the results as zeros, which no window reads), sets the variables and the window count, and refuses a
state whose fingerprint differs. The next windows then solve the same problem as the unbroken run's: the tests
hold the dispatch, state of charge and unserved power to solver tolerance with storage (`storage_hvdc`) and with
unit commitment, and show the state matters (the storage emptied, or the units off, give other windows). The
windows' balance records (`windows`, `balance`, `storage_balance`) start again empty.

## Limits

- Processes, global constraints, multi-period and stochastic networks are refused (stores since 0.2, if not cyclic
  or extendable).
- Hourly snapshots only, a horizon that is a whole number of windows.
- No prices under unit commitment, unless linearized.
- Shedding covers shortfalls, not surpluses: a window that can't turn supply down fails.
- Transformers' flows are not outputs (their losses are in `network__power_loss`).
- No water: derating, cooling and the plants' water are the driver's (Basin Ledger) and the plant user's.
