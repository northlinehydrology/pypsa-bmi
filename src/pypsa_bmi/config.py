"""The wrapper's configuration: a TOML file naming the network, or the network file alone with every default."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

# The value of lost load: what one MWh of unserved energy costs in the objective. [A] A round figure of the order
# of the offer caps U.S. markets use; it only has to be above every generator's marginal cost so that shedding is
# the last resort. It sets the bus marginal price in an hour that sheds.
DEFAULT_LOAD_SHEDDING_COST = 10_000.0

LOOKAHEAD_INPUTS = ("repeat", "network")


@dataclass
class Config:
    """How the network is dispatched.

    - ``network``: a PyPSA network file (netCDF) with fixed capacities and hourly snapshots.
    - ``window_hours``: hours kept from each window; one ``update()`` advances this far.
    - ``lookahead_hours``: hours solved past the kept ones and then discarded (cut short at the network's last
      snapshot).
    - ``solver``, ``solver_options``: passed to ``Network.optimize`` (``solver_name``, ``solver_options``).
    - ``load_shedding_cost``: marginal cost of the load-shedding generator at every bus, in the network's currency
      per MWh.
    - ``currency``: the currency the network's costs are in, for the units of the bus marginal price. The wrapper
      can't tell it from the network.
    - ``lookahead_inputs``: what the inputs are over the look-ahead hours. ``"repeat"`` repeats the window's
      inputs (tomorrow's added load and availability are taken to be today's) [A]; ``"network"`` uses the
      network's own values there (no added load, availability as in the network).
    - ``transmission_losses``: PyPSA's piecewise-linear line loss approximation, its number of tangents (0 is
      lossless, PyPSA's default).
    - ``linearized_unit_commitment``: PyPSA's relaxed unit commitment (an LP, so bus prices exist).
    """

    network: Path
    window_hours: int = 24
    lookahead_hours: int = 24
    solver: str = "highs"
    solver_options: dict[str, Any] = field(default_factory=dict)
    load_shedding_cost: float = DEFAULT_LOAD_SHEDDING_COST
    currency: str = "USD"
    lookahead_inputs: str = "repeat"
    transmission_losses: int = 0
    linearized_unit_commitment: bool = False

    @classmethod
    def load(cls, path: str | Path) -> Config:
        """Read a TOML config, or take a network file (``.nc``) with every default."""
        path = Path(path)
        if path.suffix.lower() == ".nc":
            cfg = cls(network=path)
        else:
            with open(path, "rb") as f:
                raw = tomllib.load(f)
            known = {f.name for f in fields(cls)}
            unknown = set(raw) - known
            if unknown:
                raise ValueError(f"{path}: unknown keys {sorted(unknown)}; known keys are {sorted(known)}")
            if "network" not in raw:
                raise ValueError(f"{path}: 'network' (the PyPSA network file) is required")
            net = Path(raw.pop("network"))
            cfg = cls(network=net if net.is_absolute() else path.parent / net, **raw)
        cfg.check()
        return cfg

    def check(self) -> None:
        if int(self.window_hours) != self.window_hours or self.window_hours < 1:
            raise ValueError(f"window_hours must be a positive whole number, not {self.window_hours!r}")
        if int(self.lookahead_hours) != self.lookahead_hours or self.lookahead_hours < 0:
            raise ValueError(f"lookahead_hours must be a whole number >= 0, not {self.lookahead_hours!r}")
        if self.lookahead_inputs not in LOOKAHEAD_INPUTS:
            raise ValueError(f"lookahead_inputs must be one of {LOOKAHEAD_INPUTS}, not {self.lookahead_inputs!r}")
        if not self.load_shedding_cost > 0:
            raise ValueError(f"load_shedding_cost must be > 0, not {self.load_shedding_cost!r}")
        if int(self.transmission_losses) != self.transmission_losses or self.transmission_losses < 0:
            raise ValueError(f"transmission_losses must be a whole number >= 0, not {self.transmission_losses!r}")
        self.window_hours = int(self.window_hours)
        self.lookahead_hours = int(self.lookahead_hours)
        self.transmission_losses = int(self.transmission_losses)
