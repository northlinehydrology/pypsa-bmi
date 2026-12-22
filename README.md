# pypsa-bmi

[![PyPI](https://img.shields.io/pypi/v/pypsa-bmi)](https://pypi.org/project/pypsa-bmi/)
[![test](https://github.com/northlinehydrology/pypsa-bmi/actions/workflows/test.yml/badge.svg)](https://github.com/northlinehydrology/pypsa-bmi/actions/workflows/test.yml)
[![nightly](https://github.com/northlinehydrology/pypsa-bmi/actions/workflows/nightly.yml/badge.svg)](https://github.com/northlinehydrology/pypsa-bmi/actions/workflows/nightly.yml)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24843256.svg)](https://doi.org/10.5281/zenodo.24843256)

A Basic Model Interface ([BMI 2.0](https://bmi.readthedocs.io), CSDMS) for [PyPSA](https://pypsa.org) networks, as a
rolling-window dispatch component: each `update()` solves the next day (or any window of hours) of a network built
elsewhere, and keeps it.

**pypsa-bmi is not affiliated with or endorsed by the PyPSA developers.** It is named for PyPSA so that people
looking for a BMI of it can find it.

PyPSA optimizes a set of hours at once; it doesn't step. The wrapper makes it step:

- **Rolling windows.** Each update solves the window's hours plus a look-ahead (24 and 24 by default), keeps the
  window and discards the look-ahead. Storage state of charge, and unit status under unit commitment, carry into
  the next window.
- **Inputs a coupled model can set.** Load added at a bus (a campus), each generator's available capacity (a
  derating), each line's and each link's capacity (a pipeline or a gas field losing output), hour by hour.
- **Nothing hidden.** A load-shedding generator at every bus lets a window that is short of supply solve; the
  energy it supplies is an output, unserved power, never folded into generation.
- **A balance that closes.** Every window, generation + unserved = load + losses + storage charging, to solver
  tolerance, from the outputs alone, and the same at the buses of each carrier (electricity, gas, CO2), with what
  links carry between carriers. Tests hold it.
- **Gas and power together.** Stores carried from window to window and multi-port links, so a sector network in
  PyPSA-USA's layout (gas production drawn from a store, pipelines, underground storage, gas plants as links that
  send their CO2 to a CO2 bus) dispatches day by day.

With these, a driver that steps several models one day at a time, such as
[Basin Ledger](https://github.com/northlinehydrology/basinledger), can dispatch the grid each day from the day's
loads and plant availability, and book its electricity in a ledger that must close. The wrapper knows nothing about
water.

**Status:** 0.3.0, not yet released (0.2.0, released 2026-12-10, is on [PyPI](https://pypi.org/project/pypsa-bmi/)). It works with PyPSA 1.4.0 and HiGHS
1.16 ([COMPATIBILITY.md](COMPATIBILITY.md)). CI runs it on Linux, macOS and Windows, with these checks:

- the suite: 62 tests on networks made from PyPSA's own public examples (`ac_dc_meshed`, `storage_hvdc`), with
  storage, lossy links, PyPSA's line loss approximation, unit commitment, and a gas sector in PyPSA-USA's layout
  (stores, a pipeline, underground storage, gas plants as links with a CO2 port), and on a small network with CO2
  at every kind of link port and store;
- CSDMS's BMI conformance tests, on each test network;
- the wheel installed on its own.

[docs/design.md](docs/design.md) has the design, the variable table, the energy balance, and rolling windows
compared with one full-horizon solve.

## What it shows

From `examples/daily.py`: PyPSA's `storage_hvdc` example tiled to three days, a 120 to 150 MW campus added at bus
"3", and the largest gas unit derated to 80 % on day 2. Each day's energy, in MWh:

| Day | Generation | Unserved | Load | Losses | Storage charging | Residual | Price at bus 3 (mean, a MWh) |
|---|---|---|---|---|---|---|---|
| 1 | 79,713 | 1,135 | 79,445 | 0 | 1,404 | 7e-13 | 3,955 |
| 2 | 67,902 | 4,477 | 71,811 | 0 | 569 | 2e-12 | 9,349 |
| 3 | 82,407 | 8,484 | 90,895 | 0 | -4 | -1e-12 | 8,778 |

The example network's capacities are its own optimum for 12 hours, and the tiled days with less wind are short, so
they shed; in those hours the price is the shedding cost (10,000 a MWh by default). The residual is
generation + unserved − load − losses − storage charging.

```bash
uv run python examples/daily.py
```

## Rolling windows against one solve

Where nothing links one hour to the next, rolling windows give exactly the full-horizon dispatch. Where storage or
unit commitment does, rolling can't be cheaper, and the look-ahead closes the gap. On the 7-day `storage_hvdc`:

| Look-ahead | Cost against one solve | Unserved energy (MWh), one solve / rolling |
|---|---|---|
| none | +175 % | 4,588 / 12,966 |
| 24 h | +9e-7 | 4,588 / 4,588 |
| 48 h | exact | 4,588 / 4,588 |

Without look-ahead, each window empties storage by midnight. The full table, and how it compares with what was
predicted before building, is in [docs/design.md](docs/design.md#rolling-windows-against-one-solve).

## How it works

```mermaid
flowchart LR
  subgraph PY["Your Python code"]
    D["driver: set_value(added load, availability),<br/>update(), get_value(dispatch, unserved, price)"]
    B["PypsaBmi<br/>(BMI 2.0, bmipy)"]
    D --> B
  end
  subgraph PS["PyPSA 1.4 (in process)"]
    N["the network, with load shedding<br/>and added load at every bus"]
    O["n.optimize(snapshots = window + look-ahead)<br/>linopy, HiGHS"]
  end
  B -- "the window's p_max_pu, s_max_pu, p_set;<br/>the carried state of charge" --> N
  N --> O
  O -- "the kept hours' results" --> B
```

- **Inputs** are written into the network's own series for the solved hours: availability times the network's
  `p_max_pu`, line capacity times `s_max_pu`, added load as a load at the bus. The network's own values are kept,
  so a derating never compounds.
- **The look-ahead** sees the network's own load and renewables exactly, and the inputs repeated (or not; see
  Config).
- **Carry-over.** The next window starts from the last kept hour's state of charge, after that hour's standing loss
  (PyPSA's own rolling horizon skips it; see docs/design.md). PyPSA reads unit status and dispatch for minimum up
  and down times and ramp limits from the hours already solved.
- **Restarts.** `get_state()` returns everything the next window depends on as one string (JSON): the window count,
  the hours before the next window that PyPSA reads (storage state of charge, unit status and dispatch, as many hours
  as the longest minimum up or down time) and the variables as they stand. `set_state(text)`, on a wrapper just
  initialized on the same network and config, carries on from there: the next windows solve as the unbroken run's,
  to solver tolerance. A state of another network or config is refused. After the CSDMS proposal for BMI's
  get_state and set_state (bmi PR #112).

## Install

```bash
pip install pypsa-bmi            # or: uv add pypsa-bmi
```

It needs Python 3.11 or later. PyPSA, linopy and HiGHS (highspy) come as wheels for Linux, macOS and Windows. The
development version comes from GitHub:

```bash
pip install "pypsa-bmi @ git+https://github.com/northlinehydrology/pypsa-bmi"
```

### From a source checkout

For development and the tests, with [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/northlinehydrology/pypsa-bmi && cd pypsa-bmi
uv sync
uv run pytest                                  # the suite, about two minutes
uv run python tools/bmi_conformance.py         # CSDMS's BMI conformance tests
uv run python tools/check_wheel.py             # the wheel, installed alone, against the suite
uv run python tools/rolling_vs_full.py         # the rolling-window table
```

The tests download PyPSA's example networks once, to PyPSA's cache.

## Using it

The network is a PyPSA netCDF file with fixed capacities and hourly snapshots, built elsewhere (for a basin study,
with PyPSA-USA's workflow). The config is a TOML file, or the network file alone with every default:

```toml
network = "basin.nc"
window_hours = 24               # kept per update
lookahead_hours = 24            # solved and discarded
solver = "highs"
load_shedding_cost = 10000.0    # in the network's currency per MWh
currency = "USD"                # for the units of the bus price
lookahead_inputs = "repeat"     # or "network": no added load, the network's own availability
transmission_losses = 0         # PyPSA's line loss approximation (tangents); 0 is lossless
linearized_unit_commitment = false

[solver_options]
threads = 1
```

```python
import numpy as np
from pypsa_bmi import PypsaBmi

m = PypsaBmi()
m.initialize("grid.toml")
W = int(m.get_time_step())                          # 24 h
bus = m.get_object_index("bus", "Bus 12")
added = np.zeros((len(m.ids["bus"]), W))
while m.get_current_time() < m.get_end_time():
    added[bus] = campus_mw_by_hour()                # the day's 24 hourly values, MW
    m.set_value("bus_load~added__power", added)
    m.update()                                      # solve the day (+ look-ahead), keep the day
    unserved = m.get_value_ptr("bus_load~unserved__power").reshape(-1, W)
    print(m.windows[-1])                            # the day's balance, MWh, with its residual
m.finalize()
```

Window arrays are entity x hour, flattened row by row (all hours of the first entity, then the next). Inputs hold
until set again; outputs are the window just solved, and NaN before the first.

## Variables

| Variable | Direction | Units | Shape |
|---|---|---|---|
| `bus_load~added__power` | in | MW | bus x hour |
| `generator__available_capacity_fraction` | in | 1 | generator x hour: multiplies `p_max_pu` |
| `line__capacity_fraction` | in | 1 | line x hour: multiplies `s_max_pu` |
| `link__capacity_fraction` | in | 1 | link x hour: multiplies `p_max_pu` and `p_min_pu` |
| `generator__power` | out | MW | generator x hour |
| `bus_load~unserved__power` | out | MW | bus x hour |
| `bus_load__power` | out | MW | bus x hour: the network's own load and the added |
| `bus__marginal_price` | out | currency MWh-1 | bus x hour (NaN under unit commitment) |
| `line__active_power`, `link_bus0__power` | out | MW | line or link x hour (a link's `p0`, what it takes at `bus0`) |
| `link_bus1__power`, `link_bus2__power`, ... | out | MW | link x hour: `p1`, `p2`, ... (negative where the link delivers); `bus2` and on only where some link uses them |
| `link_bus0_carbon-dioxide__mass_flow_rate`, `link_bus1_…`, `link_bus2_…`, ... | out | kg s-1 | link x hour: the same ports where they are CO2 buses |
| `store__power` | out | MW | store x hour, positive giving to its bus |
| `store__energy` | out | MWh | store x hour |
| `store_carbon-dioxide__mass_flow_rate`, `store_carbon-dioxide__mass` | out | kg s-1, kg | store x hour: stores at CO2 buses |
| `bus_carbon-dioxide__marginal_price` | out | currency kg-1 | bus x hour: CO2 buses |
| `bus_load_carbon-dioxide__mass_flow_rate`, `bus_load~unserved_carbon-dioxide__mass_flow_rate` | out | kg s-1 | bus x hour: CO2 buses, where a load sits at one |
| `generator_carbon-dioxide__mass_flow_rate` | out | kg s-1 | generator x hour: generators at CO2 buses |
| `storage-unit__power` | out | MW | storage x hour, positive discharging |
| `storage-unit__energy` | out | MWh | storage x hour |
| `network__power_loss` | out | MW | 1 x hour |
| `bus__nominal_voltage`, `generator__nominal_power`, `line__nominal_apparent_power`, `link__nominal_power`, `storage-unit__nominal_power`, `storage-unit__energy_capacity`, `store__energy_capacity`, `store_carbon-dioxide__mass_capacity`, `generator_carbon-dioxide__nominal_mass_flow_rate`, `link_carbon-dioxide__nominal_mass_flow_rate` | out | kV, MW, MVA, MW, MW, MWh, MWh, kg, kg s-1, kg s-1 | points |

**CO2 has its own variables.** PyPSA counts CO2 at a CO2 bus (carrier `co2`, or `co2 ` and a word) in t and t/h.
Those values are in the carbon-dioxide variables, in kg and kg s-1 (and the price per kg), which are NaN everywhere
else; the power and energy variables are NaN at CO2 buses, and the losses and network-wide balance leave CO2 out.
The carbon-dioxide variables are returned only where the network has a CO2 bus, and the load, generator and
link-rating ones only where it has a load, a generator or a link's `bus0` at one, so emissions that reach a CO2 bus
without a link (PyPSA-Eur's process emissions) show in kg s-1 as well.

Each kind of object (bus, generator, line, link, storage, store) has a window grid (uniform rectilinear, objects x hours)
and a points grid with each object's coordinates: buses where the network puts them, generators and storage at
their bus (stores too), lines and links at the midpoint of their buses. The wrapper's own load-shedding generators are not in
the generator grids. More in [docs/design.md](docs/design.md#variables).

### Standard names

The names are CSDMS Standard Names (CSN). The CSN registry, last changed in 2016, has almost no power-system
names, so all 31 here are new, built by its rules. [docs/standard-names.md](docs/standard-names.md) lists each one
with its PyPSA variable and the closest registry name, and a test holds that list to the wrapper. 0.3.0 renamed 13
of them; the old and new names are listed there.

## What it refuses

A network it can't dispatch faithfully in rolling windows raises at `initialize`, with every reason:
extendable capacities (stores' too), global constraints (a CO2 cap over the horizon), cyclic storage and cyclic
stores, links that run both ways with efficiency below 1 (they make energy running backwards) or with a third port,
snapshots that aren't hourly with weight 1, and a horizon that isn't a whole number of windows. `check_network(n, window_hours)` lists them without raising.
The study that builds the network settles each one.

Load shedding covers too little supply, not too much: a window where units must run above the load (minimum load,
minimum up time) has no solution, and `update()` says which window.

## Cite

Cite the DOI for all versions, [10.5281/zenodo.24843256](https://doi.org/10.5281/zenodo.24843256), which always points to the latest
release; see [CITATION.cff](CITATION.cff). PyPSA: Brown, Hörsch and Schlachtberger (2018), *PyPSA: Python for Power System
Analysis*, Journal of Open Research Software 6(1), doi:10.5334/jors.188.

## License

pypsa-bmi is BSD 3-Clause ([LICENSE](LICENSE)), like the other Basin Ledger packages. PyPSA, which it depends on and does not
include, has its own license (MIT).
