"""A PyPSA network as a BMI 2.0 component that dispatches one window of hours per update."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import pypsa
from bmipy import Bmi

from . import state as ST
from .config import Config
from .network import bus_xy, check_network, point_xy

logger = logging.getLogger(__name__)

SHED_CARRIER = "load shedding"
SHED_SUFFIX = " load shedding"
ADDED_SUFFIX = " added load"

# Object kinds: (kind, PyPSA component). "network" is the whole network, one object.
KINDS = (("bus", "Bus"), ("generator", "Generator"), ("line", "Line"), ("link", "Link"),
         ("storage", "StorageUnit"), ("store", "Store"), ("network", None))


def link_ports(n: pypsa.Network) -> list[int]:
    """The link ports in use besides bus0: 1, and 2, 3, ... where some link names a bus there (a multi-port link,
    such as a gas plant that also sends its CO2 to a CO2 bus)."""
    ports = [1]
    k = 2
    while f"bus{k}" in n.links:
        if (n.links[f"bus{k}"].fillna("") != "").any():
            ports.append(k)
        k += 1
    return ports


def bus_carrier(n: pypsa.Network) -> pd.Series:
    """Each bus's carrier (PyPSA's default, AC, where none is given)."""
    c = n.buses.carrier.fillna("").astype(str)
    return c.where(c != "", "AC")


# PyPSA counts CO2 in t, and its flows in t/h; the BMI gives them in SI units.
KG_PER_T = 1000.0
KG_S_PER_T_H = 1000.0 / 3600.0


def is_co2_carrier(carrier: str) -> bool:
    """A CO2 bus's carrier, as PyPSA-USA and PyPSA-Eur name them: ``co2``, or ``co2`` and a word (``co2 stored``,
    ``co2 sequestered``), in any case. Everything at such a bus is t of CO2 (t/h for flows), not MW."""
    c = str(carrier).strip().lower()
    return c == "co2" or c.startswith("co2 ")


@dataclass
class _Var:
    name: str
    kind: str          # object kind
    window: bool       # entity x hour on the kind's window grid, or one value per entity on its points grid
    units: str
    role: str          # "in" or "out"
    data: np.ndarray   # (entities, hours) or (entities,), float64, updated in place


@dataclass
class _Grid:
    kind: str
    window: bool
    size: int
    shape: tuple[int, ...]
    xy: np.ndarray | None


class PypsaBmi(Bmi):
    """A PyPSA network dispatched in rolling windows: each ``update()`` solves the next window of hours.

    One step is one window of ``window_hours`` hourly snapshots (24 by default). The window is solved with
    ``lookahead_hours`` more (24 by default), which are then discarded. Times are hours since the network's first
    snapshot.

    Inputs set before an ``update()`` apply to the window it solves. Outputs after an ``update()`` are that
    window's kept hours. Window variables are entity x hour arrays, flattened row by row (all hours of the first
    entity, then the next).

    A load-shedding generator at every bus, bounded by the bus's load, lets every window solve; the energy it
    supplies is ``bus_load~unserved__power``.
    """

    def __init__(self) -> None:
        self._n: pypsa.Network | None = None
        self.cfg: Config | None = None

    # ----------------------------------------------------------------- set-up
    def initialize(self, config_file: str | None = None) -> None:
        """Read the config (TOML) or a network file (``.nc``, every default), check the network and get it ready.

        Raises ``ValueError`` listing everything about the network that rolling windows can't take.
        """
        if config_file is None:
            raise ValueError("initialize needs a config file (TOML) or a PyPSA network file (.nc)")
        cfg = Config.load(config_file)
        n = pypsa.Network(str(cfg.network))
        problems = check_network(n, cfg.window_hours)
        if problems:
            raise ValueError(f"{cfg.network} can't be dispatched in rolling windows:\n- " + "\n- ".join(problems))
        self._setup(n, cfg)

    def _setup(self, n: pypsa.Network, cfg: Config) -> None:
        self._n, self.cfg = n, cfg
        W = cfg.window_hours
        self._sns = n.snapshots
        self._T = len(self._sns)
        self._k = 0  # windows solved

        self.ids = {
            "bus": list(n.buses.index),
            "generator": list(n.generators.index),
            "line": list(n.lines.index),
            "link": list(n.links.index),
            "storage": list(n.storage_units.index),
            "store": list(n.stores.index),
            "network": ["network"],
        }
        buses = self.ids["bus"]
        self._shed = [b + SHED_SUFFIX for b in buses]
        self._added = [b + ADDED_SUFFIX for b in buses]
        clash = (set(self._shed) & set(n.generators.index)) | (set(self._added) & set(n.loads.index))
        if clash:
            raise ValueError(f"the network already has objects named as the wrapper's own: {sorted(clash)[:5]}")

        # The network's own series, before the wrapper scales them.
        gens = self.ids["generator"]
        self._pmaxpu0 = n.get_switchable_as_dense("Generator", "p_max_pu")[gens].to_numpy(float)
        lines = self.ids["line"]
        self._smaxpu0 = n.get_switchable_as_dense("Line", "s_max_pu")[lines].to_numpy(float) if lines else None
        links = self.ids["link"]
        self._ports = link_ports(n) if links else []
        if links:
            self._lpmax0 = n.get_switchable_as_dense("Link", "p_max_pu")[links].to_numpy(float)
            self._lpmin0 = n.get_switchable_as_dense("Link", "p_min_pu")[links].to_numpy(float)
        # The network's own load at each bus (MW, T x bus).
        own = n.get_switchable_as_dense("Load", "p_set")
        self._load_by_bus = self._by_bus(n.loads.bus)
        self._own_load = own[list(n.loads.index)].to_numpy(float) @ self._load_by_bus if len(n.loads) else \
            np.zeros((self._T, len(buses)))

        # The wrapper's own objects: load shedding and added load at every bus.
        if SHED_CARRIER not in n.carriers.index:
            n.add("Carrier", SHED_CARRIER, co2_emissions=0.0)
        n.add("Generator", self._shed, bus=buses, carrier=SHED_CARRIER, p_nom=0.0,
              marginal_cost=cfg.load_shedding_cost)
        n.add("Load", self._added, bus=buses, p_set=pd.DataFrame(0.0, index=self._sns, columns=self._added))
        # Every generator's p_max_pu and every line's s_max_pu as series the windows write into.
        pmax = pd.DataFrame(np.hstack([self._pmaxpu0, np.zeros((self._T, len(buses)))]), index=self._sns,
                            columns=gens + self._shed)
        n.generators_t.p_max_pu = pmax
        if lines:
            n.lines_t.s_max_pu = pd.DataFrame(self._smaxpu0.copy(), index=self._sns, columns=lines)
        if links:
            n.links_t.p_max_pu = pd.DataFrame(self._lpmax0.copy(), index=self._sns, columns=links)
            n.links_t.p_min_pu = pd.DataFrame(self._lpmin0.copy(), index=self._sns, columns=links)
        self._loads_after = list(n.loads.index)  # the network's own loads and the added ones
        self._load_by_bus_all = self._by_bus(n.loads.bus)

        # CO2 buses, and what sits at them: their values are t and t/h, so the power and energy variables are NaN
        # there and the carbon-dioxide variables (kg, kg s-1) hold them.
        self._carrier = bus_carrier(n).reindex(buses).to_numpy()
        self._co2 = np.array([is_co2_carrier(c) for c in self._carrier], dtype=bool)
        co2_buses = set(np.array(buses, dtype=object)[self._co2])

        def at_co2(bus_of) -> np.ndarray:
            return np.array([str(b) in co2_buses for b in bus_of], dtype=bool)

        self._at_co2 = at_co2
        self._co2_gen = at_co2(n.generators.loc[gens, "bus"])
        self._co2_su = at_co2(n.storage_units.bus)
        self._co2_store = at_co2(n.stores.bus)
        self._co2_load = at_co2(n.loads.loc[self._loads_after, "bus"])
        self._co2_port = {k: at_co2(n.links[f"bus{k}"].fillna("").astype(str)) for k in [0, *self._ports]} \
            if links else {}
        has_co2 = bool(self._co2.any())
        # The CO2 twins of the bus load (and its unserved slack), the generators and the links' rating, only where the
        # network has those objects at CO2 buses: loads of its own, generators, links with a CO2 bus0.
        own_loads = [x for x in self._loads_after if x not in set(self._added)]
        co2_load = bool(at_co2(n.loads.loc[own_loads, "bus"]).any())
        co2_gen = bool(self._co2_gen.any())
        co2_link0 = bool(np.any(self._co2_port.get(0, False)))

        # Variables.
        def arr(kind, fill=np.nan, window=True):
            k = len(self.ids[kind])
            return np.full((k, W) if window else (k,), fill, dtype=float)

        cur = f"{cfg.currency} MWh-1"

        def nan_at(values, mask):
            return np.where(mask, np.nan, values)

        carbon = [
            ("bus_carbon-dioxide__marginal_price", "bus", True, f"{cfg.currency} kg-1", "out", arr("bus")),
            *((f"link_bus{k}_carbon-dioxide__mass_flow_rate", "link", True, "kg s-1", "out", arr("link"))
              for k in ([0, *self._ports] if links else [])),
            ("store_carbon-dioxide__mass_flow_rate", "store", True, "kg s-1", "out", arr("store")),
            ("store_carbon-dioxide__mass", "store", True, "kg", "out", arr("store")),
        ] if has_co2 else []
        if co2_load:
            carbon += [("bus_load_carbon-dioxide__mass_flow_rate", "bus", True, "kg s-1", "out", arr("bus")),
                       ("bus_load~unserved_carbon-dioxide__mass_flow_rate", "bus", True, "kg s-1", "out",
                        arr("bus"))]
        if co2_gen:
            carbon += [("generator_carbon-dioxide__mass_flow_rate", "generator", True, "kg s-1", "out",
                        arr("generator"))]
        carbon_points = [
            ("store_carbon-dioxide__mass_capacity", "store", False, "kg", "out",
             np.where(self._co2_store, n.stores.e_nom.to_numpy(float) * KG_PER_T, np.nan)),
        ] if has_co2 else []
        if co2_gen:
            carbon_points += [("generator_carbon-dioxide__nominal_mass_flow_rate", "generator", False, "kg s-1", "out",
                               np.where(self._co2_gen, n.generators.loc[gens, "p_nom"].to_numpy(float) * KG_S_PER_T_H,
                                        np.nan))]
        if co2_link0:
            carbon_points += [("link_carbon-dioxide__nominal_mass_flow_rate", "link", False, "kg s-1", "out",
                               np.where(self._co2_port[0], n.links.p_nom.to_numpy(float) * KG_S_PER_T_H, np.nan))]
        specs = [
            ("bus_load~added__power", "bus", True, "MW", "in", arr("bus", 0.0)),
            ("generator__available_capacity_fraction", "generator", True, "1", "in", arr("generator", 1.0)),
            ("line__capacity_fraction", "line", True, "1", "in", arr("line", 1.0)),
            ("link__capacity_fraction", "link", True, "1", "in", arr("link", 1.0)),
            ("generator__power", "generator", True, "MW", "out", arr("generator")),
            ("bus_load~unserved__power", "bus", True, "MW", "out", arr("bus")),
            ("bus_load__power", "bus", True, "MW", "out", arr("bus")),
            ("bus__marginal_price", "bus", True, cur, "out", arr("bus")),
            ("line__active_power", "line", True, "MW", "out", arr("line")),
            ("link_bus0__power", "link", True, "MW", "out", arr("link")),
            *((f"link_bus{k}__power", "link", True, "MW", "out", arr("link")) for k in self._ports),
            ("storage-unit__power", "storage", True, "MW", "out", arr("storage")),
            ("storage-unit__energy", "storage", True, "MWh", "out", arr("storage")),
            ("store__power", "store", True, "MW", "out", arr("store")),
            ("store__energy", "store", True, "MWh", "out", arr("store")),
            ("network__power_loss", "network", True, "MW", "out", arr("network")),
            *carbon,
            ("bus__nominal_voltage", "bus", False, "kV", "out", n.buses.v_nom.to_numpy(float).copy()),
            ("generator__nominal_power", "generator", False, "MW", "out",
             nan_at(n.generators.loc[gens, "p_nom"].to_numpy(float), self._co2_gen)),
            ("line__nominal_apparent_power", "line", False, "MVA", "out",
             n.lines.s_nom.to_numpy(float).copy()),
            ("link__nominal_power", "link", False, "MW", "out",
             nan_at(n.links.p_nom.to_numpy(float), self._co2_port.get(0, False))),
            ("storage-unit__nominal_power", "storage", False, "MW", "out",
             nan_at(n.storage_units.p_nom.to_numpy(float), self._co2_su)),
            ("storage-unit__energy_capacity", "storage", False, "MWh", "out",
             nan_at((n.storage_units.p_nom * n.storage_units.max_hours).to_numpy(float), self._co2_su)),
            ("store__energy_capacity", "store", False, "MWh", "out",
             nan_at(n.stores.e_nom.to_numpy(float), self._co2_store)),
            *carbon_points,
        ]
        # Kinds with no objects get no grids and no variables.
        self._vars = {s[0]: _Var(*s) for s in specs if self.ids[s[1]]}

        self._grids: list[_Grid] = []
        self._grid_of: dict[tuple[str, bool], int] = {}
        for kind, comp in KINDS:
            k = len(self.ids[kind])
            if not k:
                continue
            self._grid_of[(kind, True)] = len(self._grids)
            self._grids.append(_Grid(kind, True, k * W, (k, W), None))
            if comp is not None:
                xy = bus_xy(n, self.ids[kind]) if kind == "bus" else point_xy(n, comp, self.ids[kind])
                self._grid_of[(kind, False)] = len(self._grids)
                self._grids.append(_Grid(kind, False, k, (k,), xy))

        self.windows: list[dict[str, float]] = []      # each window's energy balance, MWh
        self.balance: dict[str, np.ndarray] = {}       # the last window's, MW by hour
        self.storage_balance: dict[str, np.ndarray] = {}  # the last window's, MWh by storage unit
        self.store_balance: dict[str, np.ndarray] = {}    # the last window's, MWh by store
        self.carrier_balance: dict[str, dict[str, np.ndarray]] = {}  # the last window's, by bus carrier, MW by hour
        self.carrier_windows: list[dict] = []             # each window's, by bus carrier, MWh

    def _by_bus(self, bus_of: pd.Series) -> np.ndarray:
        """Matrix (objects x buses) summing objects at each bus."""
        pos = pd.Index(self.ids["bus"]).get_indexer(bus_of)
        m = np.zeros((len(bus_of), len(self.ids["bus"])))
        m[np.arange(len(bus_of)), pos] = 1.0
        return m

    @property
    def network(self) -> pypsa.Network:
        """The PyPSA network, with the wrapper's load-shedding generators and added loads in it."""
        self._check_open()
        return self._n

    # ----------------------------------------------------------------- stepping
    def update(self) -> None:
        """Solve the next window, with its look-ahead, and keep its first ``window_hours``."""
        self._check_open()
        n, cfg = self._n, self.cfg
        W, L = cfg.window_hours, cfg.lookahead_hours
        s = self._k * W
        if s >= self._T:
            raise RuntimeError("the run is over: every window has been solved")
        e = min(self._T, s + W + L)
        h = e - s
        sns = self._sns[s:e]

        # Inputs over the solved hours: the window's own, then the look-ahead's.
        def over(name: str, default: float) -> np.ndarray:
            v = self._vars.get(name)
            if v is None:
                return None
            if cfg.lookahead_inputs == "repeat":
                return np.tile(v.data, (1, -(-h // W)))[:, :h]
            out = np.full((v.data.shape[0], h), default)
            out[:, :W] = v.data[:, :min(W, h)]
            return out

        avail = over("generator__available_capacity_fraction", 1.0)
        added = over("bus_load~added__power", 0.0)
        linef = over("line__capacity_fraction", 1.0)
        linkf = over("link__capacity_fraction", 1.0)
        for name, a in (("generator__available_capacity_fraction", avail), ("line__capacity_fraction", linef),
                        ("link__capacity_fraction", linkf)):
            if a is not None and (~np.isfinite(a) | (a < 0)).any():
                raise ValueError(f"{name} must be finite and >= 0")
        if not np.isfinite(added).all():
            raise ValueError("bus_load~added__power must be finite")
        if (added[self._co2] != 0).any():
            raise ValueError("bus_load~added__power must be 0 at a CO2 bus: it is power, and a CO2 bus holds t/h")

        gens = self.ids["generator"]
        pmax = n.generators_t.p_max_pu
        if gens:
            pmax.iloc[s:e, pmax.columns.get_indexer(gens)] = self._pmaxpu0[s:e] * avail.T
        if linef is not None:
            n.lines_t.s_max_pu.iloc[s:e] = self._smaxpu0[s:e] * linef.T
        if linkf is not None:   # both bounds, so a link that is out can't run either way (or at its minimum)
            n.links_t.p_max_pu.iloc[s:e] = self._lpmax0[s:e] * linkf.T
            n.links_t.p_min_pu.iloc[s:e] = self._lpmin0[s:e] * linkf.T
        n.loads_t.p_set.iloc[s:e, n.loads_t.p_set.columns.get_indexer(self._added)] = added.T

        # Load shedding: at most the bus's load in each hour.
        load = np.clip(self._own_load[s:e] + added.T, 0.0, None)        # hours x buses
        cap = load.max(axis=0)
        n.generators.loc[self._shed, "p_nom"] = cap
        pmax.iloc[s:e, pmax.columns.get_indexer(self._shed)] = np.divide(
            load, cap, out=np.zeros_like(load), where=cap > 0)

        # Storage starts where the last kept hour left it. PyPSA adds state_of_charge_initial to the first hour's
        # balance without the hour's standing loss (constraints.py, define_storage_unit_constraints), so the
        # carried state of charge is passed in after that loss, and the first hour of this window loses what the
        # same hour of one full-horizon solve does. (PyPSA's own optimize_with_rolling_horizon passes it in whole,
        # which gives back an hour of standing loss at every window boundary.) Unit status and the dispatch
        # before the window, for unit commitment and ramp limits, PyPSA reads from the hours already solved.
        su = self.ids["storage"]
        soc0 = None
        if su:
            if s:
                soc0 = n.storage_units_t.state_of_charge.loc[self._sns[s - 1], su].to_numpy(float)
                sl = n.get_switchable_as_dense("StorageUnit", "standing_loss", self._sns[s:s + 1])[su]
                n.storage_units.loc[su, "state_of_charge_initial"] = soc0 * (1.0 - sl.to_numpy(float)[0])
            else:
                soc0 = n.storage_units.loc[su, "state_of_charge_initial"].to_numpy(float)
        # Stores the same way: PyPSA's first hour is e = e_initial - p, with no standing loss on e_initial
        # (define_store_constraints), so the carried energy goes in after the hour's loss.
        st = self.ids["store"]
        e0 = None
        if st:
            if s:
                e0 = n.stores_t.e.loc[self._sns[s - 1], st].to_numpy(float)
                sl = n.get_switchable_as_dense("Store", "standing_loss", self._sns[s:s + 1])[st]
                n.stores.loc[st, "e_initial"] = e0 * (1.0 - sl.to_numpy(float)[0])
            else:
                e0 = n.stores.loc[st, "e_initial"].to_numpy(float)

        kwargs = {}
        if cfg.transmission_losses:
            kwargs["transmission_losses"] = cfg.transmission_losses
        if cfg.linearized_unit_commitment:
            kwargs["linearized_unit_commitment"] = True
        status, condition = n.optimize(snapshots=sns, solver_name=cfg.solver,
                                       solver_options=dict(cfg.solver_options),
                                       include_objective_constant=False, **kwargs)
        if status != "ok":
            raise RuntimeError(f"window {self._k} ({sns[0]} to {sns[-1]}) didn't solve: {status}, {condition}")

        self._read(s, s + W, soc0 if su else None, e0)
        self._k += 1

    def _read(self, s: int, e: int, soc0, e0=None) -> None:
        n, v = self._n, self._vars
        kept = self._sns[s:e]

        def take(df: pd.DataFrame, cols) -> np.ndarray:
            return df.reindex(index=kept, columns=cols).to_numpy(float).T

        gens, buses = self.ids["generator"], self.ids["bus"]

        def split(values, mask, factor):
            """Rows at a CO2 bus to the carbon-dioxide variable (times ``factor``), the rest to the power one."""
            mask = np.asarray(mask, dtype=bool)[:, None]
            return np.where(mask, np.nan, values), np.where(mask, values * factor, np.nan)

        gp = n.generators_t.p
        if gens:
            power, mass = split(take(gp, gens), self._co2_gen, KG_S_PER_T_H)
            v["generator__power"].data[:] = power
            if "generator_carbon-dioxide__mass_flow_rate" in v:
                v["generator_carbon-dioxide__mass_flow_rate"].data[:] = mass
        shed = take(gp, self._shed)
        power, mass = split(shed, self._co2, KG_S_PER_T_H)
        v["bus_load~unserved__power"].data[:] = power
        if "bus_load~unserved_carbon-dioxide__mass_flow_rate" in v:
            v["bus_load~unserved_carbon-dioxide__mass_flow_rate"].data[:] = mass
        lp = take(n.loads_t.p, self._loads_after)                    # loads x hours
        power, mass = split(self._load_by_bus_all.T @ lp, self._co2, KG_S_PER_T_H)
        v["bus_load__power"].data[:] = power
        if "bus_load_carbon-dioxide__mass_flow_rate" in v:
            v["bus_load_carbon-dioxide__mass_flow_rate"].data[:] = mass
        # A mixed-integer window (unit commitment) has no duals: the price is NaN, never PyPSA's zeros.
        mp = n.buses_t.marginal_price
        integer = "I" in n.model.type
        price = take(mp, buses) if not (mp.empty or integer) else np.full((len(buses), len(kept)), np.nan)
        power, mass = split(price, self._co2, 1.0 / KG_PER_T)        # currency per t to per kg
        v["bus__marginal_price"].data[:] = power
        if "bus_carbon-dioxide__marginal_price" in v:
            v["bus_carbon-dioxide__marginal_price"].data[:] = mass
        if self.ids["line"]:
            v["line__active_power"].data[:] = take(n.lines_t.p0, self.ids["line"])
        if self.ids["link"]:
            for k in [0, *self._ports]:
                p = take(n.links_t[f"p{k}"], self.ids["link"])
                power, mass = split(p if k == 0 else np.nan_to_num(p), self._co2_port[k], KG_S_PER_T_H)
                v[f"link_bus{k}__power"].data[:] = power
                if f"link_bus{k}_carbon-dioxide__mass_flow_rate" in v:
                    v[f"link_bus{k}_carbon-dioxide__mass_flow_rate"].data[:] = mass
        st = self.ids["store"]
        if st:
            power, mass = split(take(n.stores_t.p, st), self._co2_store, KG_S_PER_T_H)
            v["store__power"].data[:] = power
            if "store_carbon-dioxide__mass_flow_rate" in v:
                v["store_carbon-dioxide__mass_flow_rate"].data[:] = mass
            energy, mass = split(take(n.stores_t.e, st), self._co2_store, KG_PER_T)
            v["store__energy"].data[:] = energy
            if "store_carbon-dioxide__mass" in v:
                v["store_carbon-dioxide__mass"].data[:] = mass
        su = self.ids["storage"]
        if su:
            m_su = self._co2_su[:, None]
            v["storage-unit__power"].data[:] = np.where(m_su, np.nan, take(n.storage_units_t.p, su))
            v["storage-unit__energy"].data[:] = np.where(m_su, np.nan, take(n.storage_units_t.state_of_charge, su))

        # Losses: what every branch takes in at its ports, summed (zero for a lossless branch), at every bus but CO2
        # buses: what a link sends to a CO2 bus is t/h, not a loss of power.
        loss = np.zeros(len(kept))
        for comp in ("Line", "Transformer", "Link"):
            names = list(n.components[comp].static.index)
            if not names:
                continue
            static, dyn = n.components[comp].static, n.components[comp].dynamic
            ports = sorted(k for k in dyn.keys() if k.startswith("p") and k[1:].isdigit())
            for p in ports:
                df = dyn[p]
                if df.empty or not set(names) & set(df.columns) or f"bus{p[1:]}" not in static:
                    continue
                keep = ~self._at_co2(static.loc[names, f"bus{p[1:]}"].fillna("").astype(str))
                loss += (np.nan_to_num(take(df, names)) * keep[:, None]).sum(axis=0)
        v["network__power_loss"].data[0] = loss

        # The window's energy balance, network-wide, MW by hour, at every bus but CO2 buses (their t/h balance is
        # in carrier_balance): generation + unserved = load + losses + storage charging.
        def total(values, mask):
            return np.where(np.asarray(mask, dtype=bool)[:, None], 0.0, values).sum(axis=0)

        gen = total(take(gp, gens) * n.generators.loc[gens, "sign"].to_numpy(float)[:, None], self._co2_gen) \
            if gens else np.zeros(len(kept))
        charging = -total(take(n.storage_units_t.p, su), self._co2_su) if su else np.zeros(len(kept))
        b = {"generation": gen, "unserved": total(shed, self._co2), "load": total(lp, self._co2_load),
             "losses": loss, "storage_charging": charging}
        if st:
            b["store_charging"] = -total(take(n.stores_t.p, st), self._co2_store)
        b["residual"] = (b["generation"] + b["unserved"] - b["load"] - b["losses"] - b["storage_charging"]
                         - b.get("store_charging", 0.0))
        self.balance = b
        self.windows.append({"window": self._k, "start_hour": s, **{k: float(x.sum()) for k, x in b.items()}})
        if su:
            self.storage_balance = self._storage_balance(kept, su, soc0)
        if st:
            self.store_balance = self._store_balance(kept, st, e0)
        self.carrier_balance = self._carrier_balance(kept)
        self.carrier_windows.append({"window": self._k, "start_hour": s,
                                     **{c: {k: float(x.sum()) for k, x in b.items()}
                                        for c, b in self.carrier_balance.items()}})

    def _carrier_balance(self, kept) -> dict[str, dict[str, np.ndarray]]:
        """The window's energy balance at the buses of each carrier, MW by hour (each carrier in its own units:
        MW of electricity at AC buses, MW of gas at gas buses, t/h of CO2 at a CO2 bus):

            generation + unserved + storage + stores + links = load + line losses

        ``links`` is what links put into the carrier's buses, less what they take out: a gas plant takes from gas
        and puts into AC (and CO2), a pipeline takes in more than it puts out at its own carrier's buses. Lines and
        transformers join buses of one carrier, so their losses stay in it."""
        n = self._n
        buses = self.ids["bus"]
        pos = pd.Index(buses)
        H = len(kept)

        def take(df, cols):
            return np.nan_to_num(df.reindex(index=kept, columns=cols).to_numpy(float))   # hours x objects

        def at(values, bus_of):       # hours x objects -> hours x buses
            out = np.zeros((H, len(buses)))
            np.add.at(out.T, pos.get_indexer(bus_of), values.T)
            return out

        terms = {}
        g = n.generators
        own = [x for x in g.index if x not in set(self._shed)]
        terms["generation"] = at(take(n.generators_t.p, own) * g.loc[own, "sign"].to_numpy(float), g.loc[own, "bus"])
        terms["unserved"] = at(take(n.generators_t.p, self._shed), g.loc[self._shed, "bus"])
        terms["load"] = at(take(n.loads_t.p, self._loads_after), n.loads.loc[self._loads_after, "bus"])
        su, st = self.ids["storage"], self.ids["store"]
        terms["storage"] = at(take(n.storage_units_t.p, su), n.storage_units.loc[su, "bus"]) if su else 0.0
        terms["stores"] = at(take(n.stores_t.p, st), n.stores.loc[st, "bus"]) if st else 0.0
        lines = np.zeros((H, len(buses)))
        for comp in ("Line", "Transformer"):
            names = list(n.components[comp].static.index)
            if names:
                for k in (0, 1):
                    lines -= at(take(n.components[comp].dynamic[f"p{k}"], names),
                                n.components[comp].static.loc[names, f"bus{k}"])
        terms["line_losses"] = -lines
        links = np.zeros((H, len(buses)))
        names = self.ids["link"]
        for k in ([0, *self._ports] if names else []):
            bus_k = n.links.loc[names, f"bus{k}"].fillna("").astype(str)
            used = [x for x, b in zip(names, bus_k) if b]
            if used:
                links -= at(take(n.links_t[f"p{k}"], used), bus_k[used])
        terms["links"] = links
        out = {}
        for c in pd.unique(self._carrier):
            sel = self._carrier == c
            b = {k: (v[:, sel].sum(axis=1) if isinstance(v, np.ndarray) else np.zeros(H)) for k, v in terms.items()}
            b["residual"] = (b["generation"] + b["unserved"] + b["storage"] + b["stores"] + b["links"]
                             - b["load"] - b["line_losses"])
            out[str(c)] = b
        return out

    def _store_balance(self, kept, st, e0) -> dict[str, np.ndarray]:
        """Each store's energy over the kept hours, MWh: start = end + drawn + standing losses (``drawn`` is what it
        gave its bus, less what it took). As for storage units, PyPSA's first hour loses nothing of the start."""
        n = self._n

        def take(df):
            return df.reindex(index=kept, columns=st).fillna(0.0).to_numpy(float)

        e = take(n.stores_t.e)
        prev = np.vstack([e0[None, :], e[:-1]])
        sl = n.get_switchable_as_dense("Store", "standing_loss", kept)[st].to_numpy(float).copy()
        if kept[0] == self._sns[0]:
            sl[0] = 0.0
        out = {"start": e0.copy(), "end": e[-1].copy(), "drawn": take(n.stores_t.p).sum(axis=0),
               "standing_losses": (sl * prev).sum(axis=0)}
        out["residual"] = out["start"] - out["end"] - out["drawn"] - out["standing_losses"]
        return out

    def _storage_balance(self, kept, su, soc0) -> dict[str, np.ndarray]:
        """Each storage unit's energy over the kept hours, MWh: start + stored + inflow = end + drawn + standing
        losses + spill.

        ``start`` is the state of charge the window starts from. In the network's first hour PyPSA applies no
        standing loss to ``state_of_charge_initial``; after that every hour loses ``standing_loss`` of the hour
        before, across window boundaries too.
        """
        n = self._n

        def take(df):
            return df.reindex(index=kept, columns=su).fillna(0.0).to_numpy(float)

        soc = take(n.storage_units_t.state_of_charge)
        prev = np.vstack([soc0[None, :], soc[:-1]])
        p_store = take(n.storage_units_t.p_store)
        p_disp = take(n.storage_units_t.p_dispatch)
        spill = take(n.storage_units_t.spill)
        inflow = n.get_switchable_as_dense("StorageUnit", "inflow", kept)[su].to_numpy(float)
        sl = n.get_switchable_as_dense("StorageUnit", "standing_loss", kept)[su].to_numpy(float).copy()
        if kept[0] == self._sns[0]:
            sl[0] = 0.0
        eff_s = n.get_switchable_as_dense("StorageUnit", "efficiency_store", kept)[su].to_numpy(float)
        eff_d = n.get_switchable_as_dense("StorageUnit", "efficiency_dispatch", kept)[su].to_numpy(float)
        out = {
            "start": soc0.copy(),
            "stored": (eff_s * p_store).sum(axis=0),
            "inflow": inflow.sum(axis=0),
            "end": soc[-1].copy(),
            "drawn": (p_disp / eff_d).sum(axis=0),
            "standing_losses": (sl * prev).sum(axis=0),
            "spill": spill.sum(axis=0),
            "charging": (p_store - p_disp).sum(axis=0),
        }
        out["residual"] = (out["start"] + out["stored"] + out["inflow"] - out["end"] - out["drawn"]
                           - out["standing_losses"] - out["spill"])
        return out

    def update_until(self, time: float) -> None:
        """Solve windows until ``time``, which must fall on a window's end."""
        self._check_open()
        W = self.cfg.window_hours
        if time % W or time > self.get_end_time() or time < self.get_current_time():
            raise ValueError(f"time {time} isn't a window's end between now ({self.get_current_time()}) and "
                             f"{self.get_end_time()} in steps of {W} h")
        while self.get_current_time() < time:
            self.update()

    def get_current_time(self) -> float:
        self._check_open()
        return float(self._k * self.cfg.window_hours)

    def get_start_time(self) -> float:
        return 0.0

    def get_end_time(self) -> float:
        self._check_open()
        return float(self._T)

    def get_time_step(self) -> float:
        self._check_open()
        return float(self.cfg.window_hours)

    def get_time_units(self) -> str:
        self._check_open()
        return f"h since {self._sns[0]:%Y-%m-%d %H:%M:%S}"

    def window_snapshots(self) -> pd.DatetimeIndex:
        """The kept hours of the window the next ``update()`` solves (empty when the run is over)."""
        self._check_open()
        W = self.cfg.window_hours
        return self._sns[self._k * W:(self._k + 1) * W]

    # ----------------------------------------------------------------- state (restarts)
    def get_state(self) -> str:
        """Everything the next window depends on, as one string (JSON; ``state.py``): the window count, the hours
        before the next window that PyPSA reads (storage state of charge, unit status and dispatch) and the BMI
        variables as they stand. ``set_state`` on a wrapper initialized the same way carries on from here."""
        self._check_open()
        n = self._n
        s = self._k * self.cfg.window_hours
        h = min(ST.history_hours(n), s)
        hours = {}
        for comp, attr in ST.RESULTS:
            df = n.components[comp].dynamic[attr]
            if df.empty or not h:
                continue
            hours[f"{comp}.{attr}"] = {"columns": [str(c) for c in df.columns],
                                       "values": ST.pack(df.iloc[s - h:s].to_numpy(float))}
        return json.dumps({"format": ST.FORMAT, "version": ST.VERSION, "fingerprint": ST.fingerprint(n, self.cfg),
                           "windows": self._k, "history": h, "hours": hours,
                           "variables": {k: ST.pack(v.data) for k, v in self._vars.items()}})

    def set_state(self, text: str) -> None:
        """Carry on from a state ``get_state`` gave, on a wrapper just initialized on the same network and config.
        Refused, saying why, if the state is another network's or config's."""
        self._check_open()
        x = json.loads(text)
        if x.get("format") != ST.FORMAT or x.get("version") != ST.VERSION:
            raise ValueError(f"not a {ST.FORMAT} (version {ST.VERSION}): {x.get('format')!r} {x.get('version')!r}")
        n = self._n
        if x["fingerprint"] != ST.fingerprint(n, self.cfg):
            raise ValueError("the state is of another network or config (its objects, snapshots or dispatch "
                             "settings differ)")
        k, h = int(x["windows"]), int(x["history"])
        s = k * self.cfg.window_hours
        if s > self._T or h > s:
            raise ValueError(f"the state's {k} windows don't fit this network's {self._T} hours")
        for key, part in x["hours"].items():
            comp, attr = key.split(".")
            frame = pd.DataFrame(0.0, index=n.snapshots, columns=pd.Index(part["columns"], name="name"))
            frame.iloc[s - h:s] = ST.unpack(part["values"])
            n.components[comp].dynamic[attr] = frame
        for name, v in x["variables"].items():
            self._vars[name].data[...] = ST.unpack(v)
        self._k = k
        self.windows, self.balance, self.storage_balance = [], {}, {}
        self.store_balance, self.carrier_balance, self.carrier_windows = {}, {}, []

    def finalize(self) -> None:
        self._n = None

    def _check_open(self) -> None:
        if self._n is None:
            raise RuntimeError("not initialized (or already finalized)")

    # ----------------------------------------------------------------- variables
    def get_component_name(self) -> str:
        return "PyPSA (rolling-window dispatch)"

    def get_input_var_names(self) -> tuple[str, ...]:
        return tuple(k for k, v in self._vars.items() if v.role == "in")

    def get_output_var_names(self) -> tuple[str, ...]:
        return tuple(k for k, v in self._vars.items() if v.role == "out")

    def get_input_item_count(self) -> int:
        return len(self.get_input_var_names())

    def get_output_item_count(self) -> int:
        return len(self.get_output_var_names())

    def _var(self, name: str) -> _Var:
        self._check_open()
        try:
            return self._vars[name]
        except KeyError:
            raise KeyError(f"no variable {name!r}") from None

    def get_var_grid(self, name: str) -> int:
        v = self._var(name)
        return self._grid_of[(v.kind, v.window)]

    def get_var_units(self, name: str) -> str:
        return self._var(name).units

    def get_var_type(self, name: str) -> str:
        return "float64"

    def get_var_itemsize(self, name: str) -> int:
        return 8

    def get_var_nbytes(self, name: str) -> int:
        return self._var(name).data.nbytes

    def get_var_location(self, name: str) -> str:
        return "node"

    def object_ids(self, grid: int) -> list[str]:
        """The objects of a grid, in order (a window grid's rows, a points grid's nodes)."""
        self._check_open()
        return list(self.ids[self._grids[grid].kind])

    def get_object_index(self, kind: str, object_id: str) -> int:
        """Position of an object (``kind`` is bus, generator, line, link, storage or store) in its grids."""
        self._check_open()
        return self.ids[kind].index(object_id)

    def get_value(self, name: str, dest: np.ndarray) -> np.ndarray:
        dest[:] = self._var(name).data.reshape(-1)
        return dest

    def get_value_ptr(self, name: str) -> np.ndarray:
        return self._var(name).data.reshape(-1)

    def get_value_at_indices(self, name: str, dest: np.ndarray, inds: np.ndarray) -> np.ndarray:
        dest[:] = self._var(name).data.reshape(-1)[inds]
        return dest

    def set_value(self, name: str, src: np.ndarray) -> None:
        v = self._settable(name)
        v.data.reshape(-1)[:] = np.asarray(src, dtype=float).reshape(-1)

    def set_value_at_indices(self, name: str, inds: np.ndarray, src: np.ndarray) -> None:
        v = self._settable(name)
        v.data.reshape(-1)[np.asarray(inds)] = np.asarray(src, dtype=float).reshape(-1)

    def _settable(self, name: str) -> _Var:
        v = self._var(name)
        if v.role != "in":
            raise KeyError(f"{name!r} isn't an input; inputs are {self.get_input_var_names()}")
        return v

    # ----------------------------------------------------------------- grids
    # A window grid is uniform rectilinear, rank 2: (objects, hours of the window), spacing 1 object and 1 h.
    # A points grid holds each object at its (x, y): a bus where the network puts it, a generator or storage
    # unit at its bus, a line or link at the midpoint of its buses.
    def _grid(self, grid: int) -> _Grid:
        self._check_open()
        return self._grids[grid]

    def get_grid_type(self, grid: int) -> str:
        return "uniform_rectilinear" if self._grid(grid).window else "points"

    def get_grid_rank(self, grid: int) -> int:
        return 2

    def get_grid_size(self, grid: int) -> int:
        return self._grid(grid).size

    def get_grid_node_count(self, grid: int) -> int:
        return self._grid(grid).size

    def get_grid_shape(self, grid: int, shape: np.ndarray) -> np.ndarray:
        g = self._grid(grid)
        if not g.window:
            raise NotImplementedError("points grids have no shape")
        shape[:] = g.shape
        return shape

    def get_grid_spacing(self, grid: int, spacing: np.ndarray) -> np.ndarray:
        if not self._grid(grid).window:
            raise NotImplementedError("points grids have no spacing")
        spacing[:] = (1.0, 1.0)
        return spacing

    def get_grid_origin(self, grid: int, origin: np.ndarray) -> np.ndarray:
        if not self._grid(grid).window:
            raise NotImplementedError("points grids have no origin")
        origin[:] = (0.0, 0.0)
        return origin

    def get_grid_x(self, grid: int, x: np.ndarray) -> np.ndarray:
        """x of each object, in the network's own coordinates (often longitude)."""
        g = self._grid(grid)
        if g.window:
            raise NotImplementedError("a window grid is uniform rectilinear: see its spacing and origin")
        x[:] = g.xy[:, 0]
        return x

    def get_grid_y(self, grid: int, y: np.ndarray) -> np.ndarray:
        g = self._grid(grid)
        if g.window:
            raise NotImplementedError("a window grid is uniform rectilinear: see its spacing and origin")
        y[:] = g.xy[:, 1]
        return y

    def get_grid_z(self, grid: int, z: np.ndarray) -> np.ndarray:
        raise NotImplementedError("no z")

    def get_grid_edge_count(self, grid: int) -> int:
        raise NotImplementedError("no edges")

    def get_grid_face_count(self, grid: int) -> int:
        raise NotImplementedError("no faces")

    def get_grid_edge_nodes(self, grid: int, edge_nodes: np.ndarray) -> np.ndarray:
        raise NotImplementedError("no edges")

    def get_grid_face_edges(self, grid: int, face_edges: np.ndarray) -> np.ndarray:
        raise NotImplementedError("no faces")

    def get_grid_face_nodes(self, grid: int, face_nodes: np.ndarray) -> np.ndarray:
        raise NotImplementedError("no faces")

    def get_grid_nodes_per_face(self, grid: int, nodes_per_face: np.ndarray) -> np.ndarray:
        raise NotImplementedError("no faces")

    def __repr__(self) -> str:
        if self._n is None:
            return "PypsaBmi(not initialized)"
        return (f"PypsaBmi({Path(str(self.cfg.network)).name}, {self._k}/{self._T // self.cfg.window_hours} "
                f"windows solved)")
