"""Test networks made from PyPSA's own public example networks, and nothing else.

Each builder takes an example as PyPSA ships it (``pypsa.examples``, downloaded once to PyPSA's cache) and makes it
fit for rolling-window dispatch, the way a study builds its network outside the wrapper:

1. drop the CO2 cap (a global constraint over the whole horizon);
2. snapshot weightings to 1 (``storage_hvdc`` has 3 on hourly snapshots);
3. storage not cyclic;
4. solve the example's own capacity expansion once and fix the capacities found
   (``n.optimize.fix_optimal_capacities()``);
5. tile the example's 10 or 12 hours of load and wind to ``days`` x 24 hourly snapshots, with a fixed factor per
   day on load and wind (``DAY_LOAD``, ``DAY_WIND``) so that days differ.

Every number not from the example is set here and labelled. One network is small and made here, not from an
example: ``co2``, for CO2 at every kind of link port, store, load and generator (``co2_small``).
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd
import pypsa

SOLVER_OPTIONS = {"output_flag": False, "threads": 1}

# [A] Day-to-day factors, so the tiled days differ. Load up to +/-15 %, wind from calm to windy.
DAY_LOAD = (1.00, 0.90, 1.15, 0.95, 1.05, 0.85, 1.10)
DAY_WIND = (1.00, 0.30, 1.40, 0.70, 1.20, 0.10, 0.90)

for _name in ("pypsa", "linopy", "highspy"):
    logging.getLogger(_name).setLevel(logging.ERROR)


def _prepare(n: pypsa.Network) -> pypsa.Network:
    n.remove("GlobalConstraint", n.global_constraints.index)
    n.snapshot_weightings.loc[:, :] = 1.0
    if not n.storage_units.empty:
        n.storage_units["cyclic_state_of_charge"] = False
    status, _ = n.optimize(solver_name="highs", solver_options=SOLVER_OPTIONS, include_objective_constant=False)
    assert status == "ok", status
    n.optimize.fix_optimal_capacities()
    n.model.solver_model = None
    return n


def _clear_results(n: pypsa.Network) -> None:
    for c in n.components:
        for attr, df in list(c.dynamic.items()):
            if attr in ("p", "q", "p0", "p1", "q0", "q1", "state_of_charge", "p_store", "p_dispatch", "spill",
                        "marginal_price", "status", "start_up", "shut_down", "v_ang", "mu_upper", "mu_lower",
                        "e") and not df.empty:
                c.dynamic[attr] = df.iloc[:0, :0]


def _tile(n: pypsa.Network, days: int) -> pypsa.Network:
    old = n.snapshots
    k = len(old)
    new = pd.date_range(old[0].normalize(), periods=24 * days, freq="h")
    pos = np.arange(len(new)) % k
    day = np.arange(len(new)) // 24
    load_f = np.array(DAY_LOAD)[day % len(DAY_LOAD)][:, None]
    wind_f = np.array(DAY_WIND)[day % len(DAY_WIND)][:, None]
    _clear_results(n)
    # Every input series, tiled; load and wind scaled by the day's factor.
    series = {}
    for c in n.components:
        for attr, df in c.dynamic.items():
            if df.empty:
                continue
            v = df.to_numpy()[pos]
            if (c.name, attr) == ("Load", "p_set"):
                v = v * load_f
            elif (c.name, attr) == ("Generator", "p_max_pu"):
                v = np.clip(v * wind_f, 0.0, 1.0)
            series[(c.name, attr)] = pd.DataFrame(v, index=new, columns=df.columns)
    n.set_snapshots(new)
    for (comp, attr), df in series.items():
        n.c[comp].dynamic[attr] = df
    return n


def meshed(days: int = 3) -> pypsa.Network:
    """``ac_dc_meshed``: 9 buses (AC and DC), 6 generators (gas and wind), 7 lines, 4 links, no storage."""
    return _tile(_prepare(pypsa.examples.ac_dc_meshed()), days)


def storage(days: int = 3) -> pypsa.Network:
    """``storage_hvdc``: 6 buses, 12 generators, 6 lines, 2 links and 6 storage units (6 h, 0.9 in, 0.95 out,
    1 % an hour standing loss)."""
    return _tile(_prepare(pypsa.examples.storage_hvdc()), days)


def lossy(n: pypsa.Network, efficiency: float = 0.97) -> pypsa.Network:
    """Links with an efficiency below 1 [A], so the balance has a loss term to close on. Each link that runs both
    ways becomes two, one each way (a lossy link run backwards would make energy; the wrapper refuses it)."""
    both = n.links.index[n.links.p_min_pu < 0]
    for name in both:
        link = n.links.loc[name]
        n.add("Link", f"{name} reverse", bus0=link.bus1, bus1=link.bus0, p_nom=link.p_nom * -link.p_min_pu,
              efficiency=efficiency, carrier=link.carrier)
    n.links["p_min_pu"] = 0.0
    n.links["efficiency"] = efficiency
    return n


def committable(n: pypsa.Network) -> pypsa.Network:
    """Gas units under unit commitment [A]: each gas generator with capacity split into two equal units (the
    second 0.5 a MWh dearer), each with minimum load 60 %, up and down at least 5 h, start-up cost 500 a start, and
    ramp limits of 50 % of capacity an hour. Both are on before the first hour, long enough to stop at once."""
    gas = n.generators.index[(n.generators.carrier == "gas") & (n.generators.p_nom > 0)]
    for g in gas:
        n.generators.loc[g, "p_nom"] /= 2
        row = n.generators.loc[g]
        n.add("Generator", f"{g} 2", bus=row.bus, carrier=row.carrier, p_nom=row.p_nom,
              marginal_cost=row.marginal_cost + 0.5, efficiency=row.efficiency)
    gas = n.generators.index[(n.generators.carrier == "gas") & (n.generators.p_nom > 0)]
    n.generators.loc[gas, "committable"] = True
    n.generators.loc[gas, "p_min_pu"] = 0.6
    n.generators.loc[gas, "min_up_time"] = 5
    n.generators.loc[gas, "min_down_time"] = 5
    n.generators.loc[gas, "up_time_before"] = 5   # on long enough before the start to be free to stop at once
    n.generators.loc[gas, "start_up_cost"] = 500.0
    n.generators.loc[gas, "ramp_limit_up"] = 0.5
    n.generators.loc[gas, "ramp_limit_down"] = 0.5
    return n


# [A] The gas sector added to ac_dc_meshed, laid out as PyPSA-USA lays out its natural gas sector
# (workflow/scripts/build_natural_gas.py and add_sectors.py): a gas bus per region; production as a link from a
# production bus whose store keeps count of the gas drawn (e between -e_nom and 0); a pipeline link between regions;
# underground storage as a store on its own bus with an injection and a withdrawal link; heating load on the gas
# buses; gas plants as links from their region's gas bus to their electric bus, with a second port sending their CO2
# to a CO2 bus whose store keeps it. Every number is set here, and none comes from data.
GAS_REGION = {"DE": "Frankfurt", "UK": "Manchester"}       # each gas bus sits at this electric bus's (x, y)
GAS_PRODUCTION = {"DE": 18000.0, "UK": 3000.0}             # MW of gas: enough on the mild days, short on the cold one
GAS_PRICE = {"DE": 1.5, "UK": 2.0}                         # a MWh of gas drawn
GAS_PIPELINE = 3000.0                                      # MW, DE to UK, one way
GAS_PIPELINE_EFFICIENCY = 0.99
GAS_STORAGE = {"e_nom": 100_000.0, "e_initial": 60_000.0, "e_min_pu": 0.2, "standing_loss": 1e-5,
               "charge": 1000.0, "discharge": 2500.0, "charge_efficiency": 0.99}   # UK: MWh, MW, per hour
GAS_HEATING = {"DE": 3000.0, "UK": 2000.0}                 # MW of gas
GAS_HEATING_DAY = (1.0, 2.5, 1.2)                          # the second day is the cold one (and calm: DAY_WIND)
MANCHESTER_GAS = 2500.0                                    # MW, so two regions' plants compete for gas
CO2_PER_MWH_GAS = 0.24                                     # t a MWh of gas: the example's own gas carrier


def gas_sector(n: pypsa.Network) -> pypsa.Network:
    """ac_dc_meshed with a gas sector in PyPSA-USA's layout (see GAS_REGION and the numbers above it)."""
    n.generators.loc["Manchester Gas", "p_nom"] = MANCHESTER_GAS
    for c in ("gas", "gas production", "gas storage", "gas pipeline", "co2"):
        if c not in n.carriers.index:
            n.add("Carrier", c)
    n.carriers.loc["gas", "co2_emissions"] = 0.0       # the CO2 goes to the CO2 bus instead
    n.add("Bus", "co2 atmosphere", carrier="co2", unit="t_co2")
    n.add("Store", "co2 atmosphere", bus="co2 atmosphere", carrier="co2", e_nom=1e12)
    day = np.arange(len(n.snapshots)) // 24
    for r, el in GAS_REGION.items():
        x, y = n.buses.loc[el, ["x", "y"]]
        n.add("Bus", f"{r} gas", carrier="gas", x=x, y=y, unit="MWh_th")
        n.add("Bus", f"{r} gas production", carrier="gas production", x=x, y=y)
        n.add("Store", f"{r} gas production", bus=f"{r} gas production", carrier="gas production", e_nom=1e12,
              e_min_pu=-1.0, e_max_pu=0.0)
        n.add("Link", f"{r} gas production", bus0=f"{r} gas production", bus1=f"{r} gas", carrier="gas production",
              p_nom=GAS_PRODUCTION[r], marginal_cost=GAS_PRICE[r])
        heat = GAS_HEATING[r] * np.array(GAS_HEATING_DAY)[day % len(GAS_HEATING_DAY)]
        n.add("Load", f"{r} gas heating", bus=f"{r} gas", carrier="gas", p_set=pd.Series(heat, index=n.snapshots))
    n.add("Link", "DE UK pipeline", bus0="DE gas", bus1="UK gas", carrier="gas pipeline", p_nom=GAS_PIPELINE,
          efficiency=GAS_PIPELINE_EFFICIENCY)
    g = GAS_STORAGE
    n.add("Bus", "UK gas storage", carrier="gas storage", x=n.buses.at["Manchester", "x"],
          y=n.buses.at["Manchester", "y"])
    n.add("Store", "UK gas storage", bus="UK gas storage", carrier="gas storage", e_nom=g["e_nom"],
          e_initial=g["e_initial"], e_min_pu=g["e_min_pu"], standing_loss=g["standing_loss"])
    n.add("Link", "UK charge gas storage", bus0="UK gas", bus1="UK gas storage", carrier="gas storage",
          p_nom=g["charge"], efficiency=g["charge_efficiency"])
    n.add("Link", "UK discharge gas storage", bus0="UK gas storage", bus1="UK gas", carrier="gas storage",
          p_nom=g["discharge"])
    # gas plants: links rated on their gas, as convert_generators_2_links does
    region = {"Frankfurt Gas": "DE", "Manchester Gas": "UK", "Norway Gas": "DE"}
    for name, r in region.items():
        row = n.generators.loc[name]
        if row.p_nom > 0:
            n.add("Link", name, bus0=f"{r} gas", bus1=row.bus, bus2="co2 atmosphere", carrier="gas",
                  p_nom=row.p_nom / row.efficiency, efficiency=row.efficiency, efficiency2=CO2_PER_MWH_GAS,
                  marginal_cost=0.0)
        n.remove("Generator", name)
    return n


# [A] A small network made here for CO2: an AC bus with wind and load, a gas bus with a gas supply, and a gas plant
# whose third port sends its CO2 to a CO2 bus ("co2") with a store; a sequestration link takes CO2 from there at
# bus0 to a second CO2 bus ("co2 stored", PyPSA-Eur's name) with its own store, for a credit. Every number is set
# here, and none comes from data. Two emissions reach the "co2" bus without a link, as PyPSA-Eur adds them: a negative
# load (its oil emissions) and a must-run generator (process emissions).
CO2_PLANT = {"p_nom": 600.0, "efficiency": 0.5, "efficiency2": 0.2}    # MW of gas; t of CO2 a MWh of gas
CO2_SEQUESTRATION = {"p_nom": 10.0, "marginal_cost": -5.0}             # t/h; a credit a t
CO2_LOAD = 250.0                                                       # MW, mean
CO2_WIND = 100.0                                                       # MW
CO2_EMISSIONS_LOAD = 3.0                                               # t/h, mean, into the bus (negative load)
CO2_PROCESS = 4.0                                                      # t/h, must run


def co2_small(days: int = 2) -> pypsa.Network:
    """A gas plant sending its CO2 to a CO2 bus and store, a sequestration link from that bus to another CO2 bus and
    store, and an emissions load and a process-emissions generator at the first CO2 bus (see CO2_PLANT and the
    numbers above it)."""
    n = pypsa.Network()
    sns = pd.date_range("2026-01-01", periods=24 * days, freq="h")
    n.set_snapshots(sns)
    hour = np.arange(len(sns))
    for c in ("AC", "gas", "wind", "co2", "co2 stored"):
        n.add("Carrier", c)
    n.add("Bus", "AC", carrier="AC", x=0.0, y=0.0)
    n.add("Bus", "gas", carrier="gas", x=1.0, y=0.0)
    n.add("Bus", "co2 atmosphere", carrier="co2", x=0.0, y=1.0)
    n.add("Bus", "co2 stored", carrier="co2 stored", x=1.0, y=1.0)
    n.add("Load", "demand", bus="AC", p_set=pd.Series(CO2_LOAD + 50.0 * np.sin(2 * np.pi * hour / 24), index=sns))
    n.add("Generator", "wind", bus="AC", carrier="wind", p_nom=CO2_WIND,
          p_max_pu=pd.Series(0.5 + 0.4 * np.cos(2 * np.pi * hour / 24), index=sns))
    n.add("Generator", "gas supply", bus="gas", carrier="gas", p_nom=2000.0, marginal_cost=20.0)
    n.add("Link", "gas plant", bus0="gas", bus1="AC", bus2="co2 atmosphere", carrier="gas", **CO2_PLANT)
    n.add("Link", "co2 sequestration", bus0="co2 atmosphere", bus1="co2 stored", carrier="co2 stored",
          **CO2_SEQUESTRATION)
    n.add("Load", "oil emissions", bus="co2 atmosphere", carrier="co2",
          p_set=pd.Series(-CO2_EMISSIONS_LOAD - np.cos(2 * np.pi * hour / 24), index=sns))
    n.add("Generator", "process emissions", bus="co2 atmosphere", carrier="co2", p_nom=CO2_PROCESS, p_min_pu=1.0)
    n.add("Store", "co2 atmosphere", bus="co2 atmosphere", carrier="co2", e_nom=1e9)
    n.add("Store", "co2 stored", bus="co2 stored", carrier="co2 stored", e_nom=1e6)
    return n


def write(n: pypsa.Network, folder: Path, name: str, **config) -> Path:
    """Write the network and a config beside it; return the config's path."""
    folder.mkdir(parents=True, exist_ok=True)
    nc = folder / f"{name}.nc"
    n.export_to_netcdf(nc)
    cfg = folder / f"{name}.toml"
    config.setdefault("solver_options", SOLVER_OPTIONS)
    lines = [f'network = "{nc.name}"']
    for k, v in config.items():
        if isinstance(v, dict):
            continue
        lines.append(f"{k} = {_toml(v)}")
    for k, v in config.items():
        if isinstance(v, dict):
            lines.append(f"[{k}]")
            lines += [f"{kk} = {_toml(vv)}" for kk, vv in v.items()]
    cfg.write_text("\n".join(lines) + "\n")
    return cfg


def _toml(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return f'"{v}"'
    return repr(v)


BUILDERS = {
    "meshed": lambda: meshed(3),
    "meshed7": lambda: meshed(7),
    "storage": lambda: storage(3),
    "storage7": lambda: storage(7),
    "lossy": lambda: lossy(meshed(2)),
    "committable": lambda: committable(meshed(3)),
    "gas": lambda: gas_sector(meshed(3)),
    "co2": lambda: co2_small(2),
}


class Networks:
    """Builds each test network once and writes it, with a config, as often as asked."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.built: dict[str, pypsa.Network] = {}
        self.count = 0

    def __call__(self, name: str, **config) -> Path:
        if name not in self.built:
            self.built[name] = BUILDERS[name]()
        self.count += 1
        return write(self.built[name].copy(), self.folder, f"{name}-{self.count}", **config)
