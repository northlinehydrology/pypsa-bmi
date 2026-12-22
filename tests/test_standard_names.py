"""The variable names: each follows the CSDMS Standard Names grammar, and docs/standard-names.md lists exactly the
names the BMI returns, with each one's status in the pinned registry (tests/data/csdms_names.txt)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from pypsa_bmi import PypsaBmi

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "standard-names.md"
REGISTRY = Path(__file__).parent / "data" / "csdms_names.txt"

# The CSN grammar, from the registry's README and the standard_names package: an object part, "__", a quantity part.
CSN = re.compile(r"^[a-z]([a-zA-Z0-9~-]|_(?!_))*(__)[a-z0-9]([a-z0-9~-]|_(?!_))*[a-z0-9]$")

# Between them, these test networks have every kind of object, a link with a third port, a CO2 bus and store, and
# a load, a generator and a link's bus0 at a CO2 bus.
NETWORKS = ("storage", "gas", "co2")


@pytest.fixture(scope="module")
def names(nets) -> dict[str, str]:
    """Every name the BMI returns on the test networks, with its direction."""
    out = {}
    for net in NETWORKS:
        m = PypsaBmi()
        m.initialize(str(nets(net)))
        out.update({k: "in" for k in m.get_input_var_names()})
        out.update({k: "out" for k in m.get_output_var_names()})
        m.finalize()
    return out


def registry() -> set[str]:
    lines = REGISTRY.read_text(encoding="utf-8").splitlines()
    return {s.strip() for s in lines if s.strip() and not s.startswith("#")}


def table() -> dict[str, dict[str, str]]:
    """docs/standard-names.md's table: one row per name (the first section's; the renames below it are not read)."""
    rows = {}
    for line in DOC.read_text(encoding="utf-8").split("\n## ")[0].splitlines():
        if not line.startswith("| `"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        assert len(cells) == 7, f"a row of seven cells: {line}"
        name = cells[0].strip("`")
        assert name not in rows, f"{name} is listed twice"
        rows[name] = {"role": cells[1], "units": cells[2], "status": cells[3], "closest": cells[4].strip("`")}
    return rows


def test_the_registry_copy_is_whole():
    reg = registry()
    assert len(reg) == 3066
    assert all(CSN.match(s) for s in reg)


def test_every_name_follows_the_grammar(names):
    bad = [k for k in names if not CSN.match(k)]
    assert not bad, f"not CSDMS Standard Names: {bad}"
    # Links of more than three ports add link_bus3__... and on.
    assert all(CSN.match(f"link_bus{k}__power") for k in range(0, 12))
    assert all(CSN.match(f"link_bus{k}_carbon-dioxide__mass_flow_rate") for k in range(0, 12))


@pytest.mark.skipif(not DOC.exists(), reason="needs the source checkout")
def test_the_table_lists_exactly_the_names(names):
    rows = table()
    assert set(rows) == set(names), (f"returned, not in the table: {sorted(set(names) - set(rows))}; "
                                     f"in the table, not returned: {sorted(set(rows) - set(names))}")
    assert {k: r["role"] for k, r in rows.items()} == names


@pytest.mark.skipif(not DOC.exists(), reason="needs the source checkout")
def test_each_status_matches_the_registry():
    reg = registry()
    for name, r in table().items():
        assert r["status"] == ("registry" if name in reg else "new"), name
        if r["closest"]:
            assert r["status"] == "new", f"{name}: a closest name only for a new name"
            assert r["closest"] in reg, f"{name}: {r['closest']} isn't in the registry"
