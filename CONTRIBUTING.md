# Contributing

pypsa-bmi is a standalone BMI for PyPSA networks: any BMI framework or driver can use it. It was written so that a
power network can be dispatched a day at a time beside water models that step a day at a time, as
[Basin Ledger](https://github.com/northlinehydrology/basinledger) does. So the one promise it makes is: **every
window's energy balance closes, from PyPSA's own results, and nothing is hidden in it.**

## Ways to contribute

- **Report a bug.** Open an issue with your PyPSA, linopy and solver versions, platform and Python, what you ran
  and what happened. A small network file that shows it is the most useful thing to attach.
- **Ask for a variable.** Say what you want to read or set, which PyPSA attribute holds it, and what you would
  check it against.
- **Pull requests** are welcome for fixes, variables, tests and documentation. For a larger change (Stores, a new
  PyPSA), open an issue first.

## Rules for changes

1. **PyPSA's numbers, not ours.** Outputs are PyPSA's results for the kept hours. The wrapper computes nothing a
   result already holds.
2. **The balance closes.** A new output that is energy goes into the window's balance or the storage balance, and
   `tests/test_balance.py` holds it to solver tolerance.
3. **The network is the study's.** The wrapper refuses a network it can't dispatch faithfully and says why; it
   doesn't change it, beyond its own named objects and the inputs it is set.
4. **Public networks only** in tests and examples: PyPSA's own examples. No real network's data, and no real power
   plant named.
5. **PyPSA's behaviour is written down.** Anything PyPSA does that the windows depend on goes in
   `docs/design.md` and `COMPATIBILITY.md` with the source it comes from and a test where one can hold it.
6. **Plain writing.**

## Running the checks

```bash
uv sync
uv run pytest                              # about two minutes
uv run python tools/bmi_conformance.py     # CSDMS's BMI conformance tests
uv run python tools/check_wheel.py         # the wheel, installed alone, against the suite
uv run python tools/rolling_vs_full.py     # the rolling-window table in docs/design.md
```

## Releasing

A version bump is one change, made together:

1. `version` in `pyproject.toml` and `__version__` in `src/pypsa_bmi/__init__.py`.
2. The README, checked against the code.
3. The changelog's section for the version, from "unreleased" to the date. It becomes the GitHub release's notes.
4. `CITATION.cff`'s version (and date, once released), and `COMPATIBILITY.md` if the supported PyPSA changed.

`tests/test_release.py` fails if the versions in these files disagree. Then push a tag `v<version>`;
`.github/workflows/publish.yml` checks the tag against the version, tests on all three platforms and publishes to
PyPI by trusted publishing.
