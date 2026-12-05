"""The declarations inside a module at sign-off (#123): what the review found.

The review took the build of rules V1 to V8 (test_declarations.py), without Yosys. It found three
wrong oks made by the change, two wrong failures, and older gaps. No crash.

RULES

V9  An expectation that an operation registers names its declaration exactly. `remove_wire("w*")`
    of the escaped name `\\w* ` expected the glob `w*`, which covered a raw change of `w_other`.
V10 A port is left out by its own net or variable (the internal symbol of the port), not by its
    name. In `module sub (.q(x), y)` the port `q` is the net `x`; a variable `q` of the body was
    never recorded.
V11 `propagate_param` permits `declaration-changed` only where a parameter value changes. A call
    that changes no value permits none: it covered a raw change in an instance beside its path.
V12 A name of an expectation that is equal to the name of a change matches it, also when it holds
    a glob character: `vet.expect("declaration-changed", "top", "gb[0].v")` matches `gb[0].v`.
V13 `remove_wire` and then `add_wire` of the same name with another type expect the change of the
    declaration from the first type to the second.
V14 (second review) A port with no internal symbol (an empty port expression, `.q()`) leaves out
    nothing. Only an interface port is left out by its name. The fix of V10 fell back to the
    name, so a variable `q` of the body was hidden again.
V15 (second review; replaces V11) `propagate_param` permits no `declaration-changed`. A call that
    would change the value in use fails its own check, so a permit could only cover something
    else: the fix of V11 compared the text passed down (`1+2`) with the value (`3`) and permitted
    a raw change in the leaf.

STATED LIMITS

- What a declaration starts with is not compared: an initial value (`logic x = 4'd1`), the value
  of a net declaration (`wire x = {4{a}}`), `const`. The logic around it is the proof's.
- The body of a class is not compared: a handle records only the name of its class.
- The kind and the type of the net of a port are not compared (older: a port is compared by its
  direction, width and type text): `output wire logic y` to `output wand logic y` passes.
- An implicit net is not recorded, so a `` `default_nettype `` that changes its type passes.
- An unnamed generate block that is added renumbers the `genblkN` after it: each of their
  declarations is reported.

The review measured the snapshot on a design of 2051 instances and 106000 declarations: 0.35 s,
against 0.03 s before the change; it grows with the declarations.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet
from hdl_vet.session import Session
from override_design import Design

WHY = "covered by the test tb_top"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def build(root: Path, files: dict[str, str]) -> tuple[Vet, Path]:
    (root / "rtl").mkdir(parents=True)
    for name, text in files.items():
        (root / "rtl" / f"{name}.sv").write_bytes(text.encode())
    fl = root / "design.f"
    fl.write_bytes("".join(f"rtl/{n}.sv\n" for n in files).encode())
    return Vet(Session(fl, top="top")), root / "rtl"


def replace(vet: Vet, path: Path, old: bytes, new: bytes) -> None:
    data = vet.text(path)
    at = data.index(old)
    vet.splice(path, at, at + len(old), new, old=old, waiver=WHY)


def unexpected(result) -> list[tuple[str, str, str]]:
    return [(c.kind, c.path, c.name) for c in result.unexpected_changes]


# --- V9 ---------------------------------------------------------------------------------------------

GLOB = (
    "module top (input logic a, output logic y);\n"
    "  logic \\w* ;\n"
    "  logic [3:0] w_other;\n"
    "  assign w_other = {4{a}};\n"
    "  assign y = w_other[0];\n"
    "endmodule\n"
)


def test_the_expectation_of_remove_wire_covers_only_its_own_name(tmp_path):
    vet, rtl = build(tmp_path, {"top": GLOB})
    vet.module("top").remove_wire("w*")
    replace(vet, rtl / "top.sv", b"logic [3:0] w_other", b"logic [7:0] w_other")
    result = vet.finish()
    assert ("declaration-changed", "top", "w_other") in unexpected(result), result.report()
    assert not result.ok


# --- V10 --------------------------------------------------------------------------------------------

EXPLICIT = (
    "module sub (.q(x), y);\n"
    "  input logic [3:0] x;\n"
    "  output logic y;\n"
    "  logic [3:0] q;\n"
    "  assign q = x;\n"
    "  assign y = q[0];\n"
    "endmodule\n"
)
TOP_EXPLICIT = "module top (input logic [3:0] a, output logic y);\n  sub u (.q(a), .y(y));\nendmodule\n"


def test_a_signal_with_the_name_of_a_port_of_another_net_is_recorded(tmp_path):
    vet, _ = build(tmp_path, {"sub": EXPLICIT, "top": TOP_EXPLICIT})
    decls = vet.session.loaded.snapshot()["top.u"].decls
    assert decls.get("q") == "variable logic[3:0]", decls
    assert "x" not in decls and "y" not in decls, decls


def test_a_change_of_such_a_signal_is_reported(tmp_path):
    vet, rtl = build(tmp_path, {"sub": EXPLICIT, "top": TOP_EXPLICIT})
    replace(vet, rtl / "sub.sv", b"logic [3:0] q;", b"logic [7:0] q;")
    result = vet.finish()
    assert ("declaration-changed", "top.u", "q") in unexpected(result), result.report()


# --- V11 --------------------------------------------------------------------------------------------


def test_propagate_param_that_changes_no_value_permits_no_declaration(tmp_path):
    made = Design(tmp_path / "design")
    vet = Vet(Session(made.filelist, top="top"))
    vet.propagate_param("STAGES", to="top.u_core.u_slow")
    timer = made.path("timer")
    replace(vet, timer, b"  always_ff", b"  logic [5:0] extra;\n  always_ff")
    result = vet.finish()
    assert ("declaration-changed", "top.u_core.u_timer", "extra") in unexpected(result), result.report()


LEAF = (
    "module leaf #(parameter int W = 2) (input logic a, output logic y);\n"
    "  logic [W-1:0] q;\n  assign q = {W{a}};\n  assign y = q[0];\nendmodule\n"
)
MID_LEAF = "module mid (input logic a, output logic y);\n  leaf #(.W(3)) u_l (.a(a), .y(y));\nendmodule\n"
TOP_LEAF = "module top (input logic a, output logic y);\n  mid u_m (.a(a), .y(y));\nendmodule\n"


@pytest.mark.parametrize("default", [None, "3", "1+2", "32'd3"])
def test_propagate_param_permits_no_declaration(tmp_path, default):
    """V15: the review saw `default="1+2"` cover a raw `logic [7:0] extra;` in `leaf`."""
    vet, rtl = build(tmp_path, {"leaf": LEAF, "mid": MID_LEAF, "top": TOP_LEAF})
    vet.propagate_param("W", to="top.u_m.u_l", default=default)
    replace(vet, rtl / "leaf.sv", b"  logic [W-1:0] q;\n", b"  logic [W-1:0] q;\n  logic [7:0] extra;\n")
    result = vet.finish()
    assert ("declaration-changed", "top.u_m.u_l", "extra") in unexpected(result), result.report()


# --- V14 --------------------------------------------------------------------------------------------

EMPTY = (
    "module sub (.q(), y);\n  output y;\n  wire y;\n  logic [3:0] q;\n  assign q = '0;\n  assign y = q[0];\nendmodule\n"
)
TOP_EMPTY = "module top (input logic a, output logic y);\n  sub u (.q(), .y(y));\nendmodule\n"


def test_an_empty_port_hides_no_signal_of_its_name(tmp_path):
    vet, rtl = build(tmp_path, {"sub": EMPTY, "top": TOP_EMPTY})
    assert vet.session.loaded.snapshot()["top.u"].decls.get("q") == "variable logic[3:0]"
    replace(vet, rtl / "sub.sv", b"logic [3:0] q;", b"logic [7:0] q;")
    result = vet.finish()
    assert ("declaration-changed", "top.u", "q") in unexpected(result), result.report()


# --- V12 --------------------------------------------------------------------------------------------

GEN = (
    "module top (input logic a, output logic y);\n"
    "  for (genvar g = 0; g < 2; g++) begin : gb\n    logic [1:0] v;\n    assign v = {2{a}};\n  end\n"
    "  assign y = gb[0].v[0];\n"
    "endmodule\n"
)


def test_a_name_with_a_select_can_be_expected_as_it_is_printed(tmp_path):
    vet, rtl = build(tmp_path, {"top": GEN})
    replace(vet, rtl / "top.sv", b"logic [1:0] v;", b"logic [2:0] v;")
    for name in ("gb[0].v", "gb[1].v"):
        vet.expect("declaration-changed", "top", name, exact=True)
    result = vet.finish()
    assert result.ok, result.report()


# --- V13 --------------------------------------------------------------------------------------------

SPARE = "module top (input logic a, output logic y);\n  logic spare;\n  assign y = a;\nendmodule\n"


def test_remove_wire_then_add_wire_of_another_type_is_expected(tmp_path):
    vet, _ = build(tmp_path, {"top": SPARE})
    vet.module("top").remove_wire("spare")
    vet.module("top").add_wire("spare", 8)
    result = vet.finish()
    assert result.ok, result.report()
    assert [(c.name, c.before, c.after) for c in result.changes if c.kind == "declaration-changed"] == [
        ("spare", "variable logic", "variable logic[7:0]")
    ], result.report()


def test_remove_wire_then_add_wire_of_the_same_type_reports_nothing(tmp_path):
    vet, _ = build(tmp_path, {"top": SPARE})
    vet.module("top").remove_wire("spare")
    vet.module("top").add_wire("spare")
    result = vet.finish()
    assert result.ok, result.report()
    assert [c for c in result.changes if c.kind == "declaration-changed"] == []
