"""get_state and set_state: a wrapper restored from a state solves the next windows as the unbroken one does, to
solver tolerance, carrying storage state of charge and unit status; a state altered or of another network doesn't."""

from __future__ import annotations

import json

import numpy as np
import pytest

from pypsa_bmi import PypsaBmi
from pypsa_bmi import state as ST

OUTS = ("generator__electric_power", "storage__state_of_charge", "storage__electric_power", "bus__unserved_power",
        "store__energy", "link__active_power_flow")


def windows(m: PypsaBmi, k: int) -> dict[str, list[np.ndarray]]:
    out = {v: [] for v in OUTS if v in m.get_output_var_names()}
    for _ in range(k):
        m.update()
        for v in out:
            out[v].append(m.get_value_ptr(v).copy())
    return out


def start(cfg) -> PypsaBmi:
    m = PypsaBmi()
    m.initialize(str(cfg))
    return m


def restored(cfg, before: int, after: int, change=None):
    """The unbroken run's windows after ``before``, and the same windows from a new wrapper set to the state."""
    a = start(cfg)
    windows(a, before)
    text = a.get_state()
    want = windows(a, after)
    if change:
        text = change(text)
    b = start(cfg)
    b.set_state(text)
    assert b.get_current_time() == a.get_current_time() - after * b.get_time_step()
    return want, windows(b, after)


def close(want, got, tol=1e-6) -> bool:
    return all(np.allclose(w, g, atol=tol, rtol=0) for v in want for w, g in zip(want[v], got[v]))


@pytest.mark.parametrize("name", ["storage", "committable"])
def test_a_restored_wrapper_solves_the_next_windows_as_the_unbroken_one(nets, name):
    want, got = restored(nets(name), 1, 2)
    assert close(want, got)


def test_the_state_carries_the_storage(nets):
    """Negative control: the same state with every storage unit emptied gives other windows."""
    def emptied(text):
        x = json.loads(text)
        part = x["hours"]["StorageUnit.state_of_charge"]
        part["values"] = ST.pack(np.zeros_like(ST.unpack(part["values"])))
        return json.dumps(x)
    cfg = nets("storage")
    want, got = restored(cfg, 1, 1)
    assert close(want, got)
    assert ST.unpack(json.loads(start_and_state(cfg, 1))["hours"]["StorageUnit.state_of_charge"]["values"]).max() > 0
    want, got = restored(cfg, 1, 1, emptied)
    assert not close(want, got)


def test_the_state_carries_unit_status(nets):
    """Negative control: the units off (and not running) before the window, against on in the state, give other
    windows: their minimum down time keeps them off."""
    def flipped(text):
        x = json.loads(text)
        for key in ("Generator.status", "Generator.p"):
            part = x["hours"][key]
            part["values"] = ST.pack(np.zeros_like(ST.unpack(part["values"])))
        return json.dumps(x)
    cfg = nets("committable")
    status = ST.unpack(json.loads(start_and_state(cfg, 1))["hours"]["Generator.status"]["values"])
    assert status[-1].max() > 0.5  # some unit is on at the pause (status as the MILP solved it, 1 to rounding)
    want, got = restored(cfg, 1, 1, flipped)
    assert not close(want, got)


def start_and_state(cfg, k: int) -> str:
    m = start(cfg)
    windows(m, k)
    return m.get_state()


def test_variables_come_back_as_they_were(nets):
    cfg = nets("meshed")
    a = start(cfg)
    added = np.full((len(a.ids["bus"]), 24), 5.0)
    a.set_value("bus_electric_load__added_power", added)
    a.update()
    b = start(cfg)
    b.set_state(a.get_state())
    for v in a.get_input_var_names() + a.get_output_var_names():
        assert np.array_equal(a.get_value_ptr(v), b.get_value_ptr(v), equal_nan=True), v
    assert b.get_current_time() == 24


def test_a_state_before_any_window(nets):
    want, got = restored(nets("storage"), 0, 1)
    assert close(want, got)


def test_a_state_of_another_network_or_config_is_refused(nets):
    text = start_and_state(nets("meshed"), 1)
    with pytest.raises(ValueError, match="another network or config"):
        start(nets("storage")).set_state(text)
    with pytest.raises(ValueError, match="another network or config"):
        start(nets("meshed", lookahead_hours=0)).set_state(text)
    with pytest.raises(ValueError, match="not a pypsa-bmi state"):
        start(nets("meshed")).set_state(json.dumps({"format": "something else"}))
