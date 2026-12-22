"""The wrapper's state as one string, for restarts: ``PypsaBmi.get_state`` and ``set_state``.

After the CSDMS proposal for BMI's get_state/set_state (bmi PR #112): all that forms the model's state as a single
string, its format the modeller's. Here it is JSON, with every float array as its bytes (base64), so a state loads
to the bit.

What a window depends on from the windows before it is the network's own result for the hours just before it:

- each storage unit's state of charge and each store's energy at the last hour solved (the next window starts
  from them);
- each committable generator's and link's status, and every generator's and link's dispatch, over as many hours as
  the longest minimum up or down time (PyPSA reads them for minimum up and down times and ramp limits);

plus the window count, and the BMI variables as they stand (inputs hold until set again; outputs are the last
window's). A state carries a fingerprint of the network and the config, so it loads only into a wrapper
initialized on the same network the same way.
"""

from __future__ import annotations

import base64
import hashlib
import json

import numpy as np

FORMAT = "pypsa-bmi state"
VERSION = 2       # 2: the variables renamed to CSDMS Standard Names (0.3.0)
# (component, attribute) of the results PyPSA reads from the hours before a window
RESULTS = (("Generator", "p"), ("Generator", "status"), ("Link", "p0"), ("Link", "status"),
           ("StorageUnit", "state_of_charge"), ("Store", "e"))


def pack(a: np.ndarray) -> dict:
    a = np.ascontiguousarray(a, dtype=np.float64)
    return {"ndarray": base64.b64encode(a.tobytes()).decode("ascii"), "shape": list(a.shape)}


def unpack(x: dict) -> np.ndarray:
    return np.frombuffer(base64.b64decode(x["ndarray"]), dtype=np.float64).reshape(x["shape"]).copy()


def history_hours(n) -> int:
    """How many hours before a window PyPSA reads: one (storage, ramp limits), or the longest minimum up or down
    time of a committable generator or link, plus one."""
    h = 1
    for c in ("Generator", "Link"):
        df = n.components[c].static
        if "committable" in df and df["committable"].any():
            com = df[df["committable"]]
            h = max(h, int(np.nanmax(com[["min_up_time", "min_down_time"]].to_numpy(float))) + 1)
    return h


def fingerprint(n, cfg) -> str:
    """The network's objects and snapshots and the config's dispatch settings, hashed."""
    objects = {c: [str(x) for x in n.components[c].static.index]
               for c in ("Bus", "Generator", "Line", "Link", "StorageUnit", "Load")}
    if not n.stores.empty:       # only where there are stores, so 0.1's states of a network without them still load
        objects["Store"] = [str(x) for x in n.stores.index]
    parts = {
        "snapshots": [str(n.snapshots[0]), len(n.snapshots)],
        "objects": objects,
        "config": [cfg.window_hours, cfg.lookahead_hours, cfg.solver, cfg.load_shedding_cost, cfg.lookahead_inputs,
                   cfg.transmission_losses, cfg.linearized_unit_commitment],
    }
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()
