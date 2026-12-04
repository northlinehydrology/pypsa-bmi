from __future__ import annotations

import sys
import warnings
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings("ignore", category=DeprecationWarning)

import networks as N  # noqa: E402

from pypsa_bmi import PypsaBmi  # noqa: E402

# Solver tolerance for the energy balance: HiGHS's default primal feasibility tolerance is 1e-7 on each row;
# summed over a window's rows and scaled to a network of thousands of MW, 1e-6 MWh per MW of peak load is
# generous and still catches any term the wrapper misreads (the smallest is a storage unit's standing loss,
# ~0.1 MWh).
BALANCE_TOL = 1e-6


@pytest.fixture(scope="session")
def nets(tmp_path_factory):
    """The test networks, built once. Call with a name and config overrides; returns a config's path."""
    return N.Networks(tmp_path_factory.mktemp("networks"))


def run(cfg: Path, before_update=None) -> tuple[PypsaBmi, dict[str, np.ndarray]]:
    """Run a config to the end; return the model and each window output joined along the hours (entity x
    hours of the whole run)."""
    m = PypsaBmi()
    m.initialize(str(cfg))
    names = [k for k in m.get_output_var_names() if m.get_grid_type(m.get_var_grid(k)) == "uniform_rectilinear"]
    out = {k: [] for k in names}
    out["storage_residual"] = []
    while m.get_current_time() < m.get_end_time():
        if before_update:
            before_update(m)
        m.update()
        for k in names:
            g = m.get_var_grid(k)
            shape = np.empty(2, dtype=np.int32)
            m.get_grid_shape(g, shape)
            out[k].append(m.get_value(k, np.empty(m.get_grid_size(g))).reshape(shape))
        if m.storage_balance:
            out["storage_residual"].append(m.storage_balance["residual"])
    joined = {k: np.hstack(v) for k, v in out.items() if v and k != "storage_residual"}
    joined["storage_residual"] = np.array(out["storage_residual"])
    return m, joined
