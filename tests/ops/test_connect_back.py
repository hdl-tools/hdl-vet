"""A connection that goes back to the input design (#204).

`Instance.connect` requires a `connection-changed` at each path of the instance. A connect that
puts back the connection of the input design leaves no change, so the requirement of the first
connect was never met and the sign-off failed (measured on `main` at `43b7d36`):

    u_m.connect("a", "b", was="a")
    u_m.connect("a", "a", was="b")
    -> expected change not seen: connection-changed path=top.u_m name=a

`Instance.set_param` only permits its change, so a value put back already passes. `disconnect`
requires its change as `connect` does.

RULES

B1 A `connect` whose text is the connection of the port in the input design (compared without
   blanks) drops the `connection-changed` requirements that operations of this run registered for
   that port at the paths of the instance, and registers none. The sign-off passes. The records stay
   "applied" (the chapter on limits says so for `connect` back).
B2 This holds after a `disconnect` too: `disconnect` and then `connect` back to the input design.
B3 An expectation that the script registered with `Vet.expect` stays required.
B4 The check of the connection still holds the text: a raw edit of that connection after the
   connect back fails the sign-off.
B5 A `connect` to a text that is not the input design's still requires its change.
B6 (review) The same for `disconnect`: when the port is open (`.y()`) or not connected at all in the
   input design, a `disconnect` drops the requirements that operations of this run registered for
   the port and registers none.
B7 (second review) "Open in the input design" is decided at each path from the structural snapshot
   of the input design: the port is there with an empty connection. A port that this run added to
   the child (`add_port`, `punch_port`) was not there, so its `disconnect` keeps what it did before.
"""

from __future__ import annotations

import pytest

from hdl_vet import equiv
from override_design import Design

LEAF = "module leaf (input logic a, input logic spare, output logic y);\n  assign y = a;\nendmodule\n"
MID = "module mid (input logic a, input logic b, output logic y);\n  leaf u_l (.a(a), .spare(b), .y(y));\nendmodule\n"
TOP = "module top (input logic a, input logic b, output logic y);\n  mid u_m (.a(a), .b(b), .y(y));\nendmodule\n"
WHY = "the reviewer looked at it"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


@pytest.fixture
def design(tmp_path) -> Design:
    return Design(tmp_path / "design", {"leaf": LEAF, "mid": MID, "top": TOP})


def log(vet) -> list[tuple[str, str]]:
    return [(r.op, r.status) for r in vet.log]


# --- B1 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("back", ["a", " a "], ids=["same", "blanks"])
def test_a_connect_back_to_the_input_design_signs_off(design, back):
    vet = design.vet()
    u_m = vet.module("top").instance("u_m")
    u_m.connect("a", "b", was="a")
    u_m.connect("a", back, was="b")
    result = vet.finish()
    assert result.ok, result.report()
    assert [c for c in result.changes if c.kind == "connection-changed"] == []
    assert log(vet) == [("connect", "applied"), ("connect", "applied")]


def test_a_connect_back_in_a_child_signs_off(design):
    vet = design.vet()
    u_l = vet.module("mid").instance("u_l")
    u_l.connect("spare", "a", was="b")
    u_l.connect("spare", "b", was="a")
    result = vet.finish()
    assert result.ok, result.report()


# --- B2 ---------------------------------------------------------------------------------------------


def test_a_disconnect_and_a_connect_back_sign_off(design):
    vet = design.vet()
    u_m = vet.module("top").instance("u_m")
    u_m.disconnect("y", was="y")
    u_m.connect("y", "y")
    result = vet.finish()
    assert result.ok, result.report()


# --- B3 ---------------------------------------------------------------------------------------------


def test_an_expectation_of_the_script_stays(design):
    vet = design.vet()
    u_m = vet.module("top").instance("u_m")
    vet.expect("connection-changed", "top.u_m", "a")
    u_m.connect("a", "b", was="a")
    u_m.connect("a", "a", was="b")
    result = vet.finish()
    assert not result.ok
    assert [(e.kind, e.path, e.name) for e in result.unmatched_expects] == [("connection-changed", "top.u_m", "a")]


# --- B4 ---------------------------------------------------------------------------------------------


def test_a_raw_edit_after_the_connect_back_fails(design):
    vet = design.vet()
    u_m = vet.module("top").instance("u_m")
    u_m.connect("a", "b", was="a")
    u_m.connect("a", "a", was="b")
    design.replace(vet, "top", b".a(a)", b".a(b)", waiver=WHY)
    result = vet.finish()
    assert not result.ok
    assert ("connection-changed", "top.u_m", "a") in [(c.kind, c.path, c.name) for c in result.unexpected_changes]


# --- B5 ---------------------------------------------------------------------------------------------


def test_a_connect_to_another_text_still_requires_its_change(design):
    vet = design.vet()
    u_m = vet.module("top").instance("u_m")
    u_m.connect("a", "b", was="a")
    design.replace(vet, "top", b".a(b)", b".a(a)", waiver=WHY)  # a raw edit, not a connect, puts it back
    result = vet.finish()
    assert not result.ok
    assert [(e.kind, e.path, e.name) for e in result.unmatched_expects] == [("connection-changed", "top.u_m", "a")]


# --- B6 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("open_y", [".y()", ""], ids=["open", "absent"])
def test_a_connect_and_a_disconnect_back_to_an_open_port_sign_off(tmp_path, open_y):
    top = TOP.replace(", .y(y)", f", {open_y}" if open_y else "").replace("output logic y", "output logic z")
    vet = Design(tmp_path / "design", {"leaf": LEAF, "mid": MID, "top": top}).vet()
    u_m = vet.module("top").instance("u_m")
    u_m.connect("y", "z")
    u_m.disconnect("y")
    result = vet.finish()
    assert result.ok, result.report()


def test_a_disconnect_of_a_port_connected_in_the_input_design_still_requires_its_change(design):
    vet = design.vet()
    u_m = vet.module("top").instance("u_m")
    u_m.disconnect("y", was="y")
    design.replace(vet, "top", b".y()", b".y(y)", waiver=WHY)  # a raw edit, not a connect, puts it back
    result = vet.finish()
    assert not result.ok
    assert [(e.kind, e.path, e.name) for e in result.unmatched_expects] == [("connection-changed", "top.u_m", "y")]


# --- B7 ---------------------------------------------------------------------------------------------


def test_a_disconnect_of_a_port_that_the_run_added_signs_off(design):
    vet = design.vet()
    vet.module("mid").add_port("q", "output")
    vet.module("top").add_wire("w")
    u_m = vet.module("top").instance("u_m")
    u_m.connect("q", "w")
    u_m.disconnect("q", was="w")
    result = vet.finish()
    assert result.ok, result.report()


def test_a_disconnect_of_a_punched_port_signs_off(design):
    vet = design.vet()
    vet.punch_port("p_o", "output", to="top.u_m", signal="a")
    vet.module("top").instance("u_m").disconnect("p_o")
    result = vet.finish()
    assert result.ok, result.report()
