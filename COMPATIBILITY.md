# PyPSA versions

pypsa-bmi runs on [PyPSA](https://github.com/PyPSA/PyPSA) as published on PyPI, with no patch. It relies on how
PyPSA builds a window's problem when `n.optimize` is given a subset of snapshots:

- the storage balance's first snapshot takes `state_of_charge_initial` without standing loss
  (`define_storage_unit_constraints`), which the wrapper corrects for at each boundary (docs/design.md);
- the commitment status and dispatch before a window are read from the snapshots already solved
  (`_status_history`, `_dispatch_before`);
- a mixed-integer window gets zero marginal prices, which the wrapper reports as NaN;
- results are written only for the snapshots solved.

These are read from PyPSA's source for each version, so a version is supported only when that reading has been
done and the full suite passes on it. `pyproject.toml` pins the supported range.

| PyPSA | linopy | HiGHS (highspy) | Status | Tested on |
|---|---|---|---|---|
| 1.4.0 | 0.10.1 | 1.16.1 | **Supported** | CI on every push: Ubuntu, macOS 15 (Apple silicon) and Windows, Python from uv.lock; nightly on Python 3.11 and 3.14 with the newest dependencies. Locally: macOS 14 arm64, Python 3.13 |
| newer | | | Watched: the newest release on PyPI is tested nightly past the pin, as an early warning. Not supported until read and added here | nightly canary |
| 1.3 and earlier | | | Not supported: not read | — |

A new PyPSA is added when the four behaviours above have been checked in its source and the suite passes on all
three platforms. The storage balance test (`tests/test_balance.py`) fails if the first-snapshot behaviour changes.
