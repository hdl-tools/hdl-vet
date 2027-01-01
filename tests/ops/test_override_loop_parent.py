"""A loop that closes outside the module is refused (#241).

`override_net` writes `assign net = enable ? value : keep;`. The proof ties the enable to 0, so only the loop check
stops a value that makes a combinational loop when the enable is 1. Before #241 the check walked the module alone and
stopped at an input port. A loop through the parent or a sibling instance then signed off as `ok`. The owner chose on
2026-12-23 to fix it by a walk over the design.

PL1 The walk leaves the module through what the net drives that the parent can see: an output port, an inout port, a
    `ref` port. In every instance of the module under the top, it follows the parent's logic from that pin, with the
    rules of the walk in the module (#238), in the parent and in every module above it.
PL2 A child of the parent, a sibling of the module or another module, is not entered. Every non-output pin of it
    drives every output pin of it, as in the walk in the module. An instance of the module itself counts the same.
PL3 A value is refused with "loop" when the walk reaches an input, inout or `ref` port of the module that the value
    reads, also directly, in any instance. The value reads such a port also through the nets of the module.
PL4 A top-level port ends the walk: what is outside the top is not seen.
PL5 The walk fails closed: what it cannot follow in a parent (a call of a function that reads more than its
    arguments, a dotted or scoped name, a black box, an `alias` or a `force`) counts as reaching every port of the
    module. A call of a function that reads only its arguments is followed (LF1 of test_loop_fallbacks.py).
PL6 A value that reads a port the walk does not reach is taken and proved.
PL7 The same check holds for `replace_expr` and for the `connect` of `insert_cell_on_net`.
PL8 Every refusal starts with the operation and the module.
PL9 A child pin connected through a modport is split by the modport: an input member is a non-output pin, an output
    member an output pin, an inout or `ref` member both. A generic pin, a pin with no modport, an element of an
    array, a modport with expressions, and a child that passes the interface on keep the rule of #238: the child
    reads every name. So a member that only the parent drives is taken (OC6), and a loop through a member is
    still refused.
"""

from __future__ import annotations

import pytest

from hdl_vet.ops.common import VetError
from override_design import Design, needs_yosys

M = (
    "module m (input logic [7:0] x, input logic [7:0] z, output logic [7:0] y);\n"
    "  logic [7:0] t;\n  assign t = x;\n  assign y = t;\nendmodule\n"
)
N = "module n (input logic [7:0] a, output logic [7:0] b);\n  assign b = a + 8'd1;\nendmodule\n"
CELL = (
    "module gate_c (input logic [7:0] d_i, input logic e_i, input logic [7:0] k_i, output logic [7:0] q_o);\n"
    "  assign q_o = e_i ? k_i : d_i;\nendmodule\n"
)
SIBLINGS = (
    "module top (input logic [7:0] x, output logic [7:0] y, output logic [7:0] y1);\n"
    "  m u0 (.x(x), .z(y1), .y(y));\n  m u1 (.x(x), .z(y), .y(y1));\nendmodule\n"
)
BACK = (
    "module top (input logic [7:0] x, output logic [7:0] y);\n"
    "  logic [7:0] w;\n  assign w = y ^ x;\n  m u0 (.x(x), .z(w), .y(y));\nendmodule\n"
)
THROUGH_N = (
    "module top (input logic [7:0] x, output logic [7:0] y);\n"
    "  logic [7:0] w;\n  n v0 (.a(y), .b(w));\n  m u0 (.x(x), .z(w), .y(y));\nendmodule\n"
)
TWO_UP = (
    "module mid (input logic [7:0] x, input logic [7:0] z, output logic [7:0] y);\n"
    "  m u0 (.x(x), .z(z), .y(y));\nendmodule\n"
    "module top (input logic [7:0] x, output logic [7:0] y);\n"
    "  mid k0 (.x(x), .z(y), .y(y));\nendmodule\n"
)
NO_LOOP = (
    "module top (input logic [7:0] x, input logic [7:0] q, output logic [7:0] y);\n"
    "  m u0 (.x(x), .z(q), .y(y));\nendmodule\n"
)
CALL = (
    "module top (input logic [7:0] x, input logic [7:0] q, output logic [7:0] y);\n"
    "  function automatic logic [7:0] f(input logic [7:0] i);\n    return i ^ y;\n  endfunction\n"
    "  logic [7:0] w;\n  assign w = f(q);\n  m u0 (.x(x), .z(w), .y(y));\nendmodule\n"
)


def vet_of(tmp_path, top, *, m=M, count=1):
    v = Design(tmp_path / "d", {"m": m, "n": N, "gate_c": CELL, "top": top}).vet()
    first = "top.k0.u0" if "module mid" in top else "top.u0"
    v.punch_port("test_en", "input", to=first, all_instances=True)
    return v, v.module("m", count)


def loop(call, op="override_net"):
    with pytest.raises(VetError) as e:
        call()
    text = str(e.value)
    assert text.startswith(f"{op} m: "), text
    assert "loop" in text, text
    return text


@needs_yosys
def test_the_check_holds_today_without_a_parent_loop(tmp_path):
    """PL4, PL6: `z` is driven by a port of the top, and the walk ends there."""
    v, m = vet_of(tmp_path, NO_LOOP)
    m.override_net("t", "z", enable="test_en")
    r = v.finish()
    assert r.ok, r
    assert [e.status for e in r.equivalence if e.module == "m"] == ["proved"]


def test_a_loop_through_a_sibling_instance(tmp_path):
    """PL1, PL3: u0.y drives u1.z, u1.y drives u0.z."""
    _, m = vet_of(tmp_path, SIBLINGS, count=2)
    loop(lambda: m.override_net("t", "z", enable="test_en"))


def test_a_loop_through_the_logic_of_the_parent(tmp_path):
    """PL1, PL3."""
    _, m = vet_of(tmp_path, BACK)
    loop(lambda: m.override_net("t", "z", enable="test_en"))


def test_a_loop_through_another_child_of_the_parent(tmp_path):
    """PL2."""
    _, m = vet_of(tmp_path, THROUGH_N)
    loop(lambda: m.override_net("t", "z", enable="test_en"))


def test_a_loop_two_levels_up(tmp_path):
    """PL1: the loop closes in `top`, above `mid`."""
    _, m = vet_of(tmp_path, TWO_UP)
    loop(lambda: m.override_net("t", "z", enable="test_en"))


def test_a_value_that_reads_the_port_through_a_net(tmp_path):
    """PL3: the value reads `s`, and `s` reads `z`."""
    m_text = M.replace("  assign t = x;\n", "  logic [7:0] s;\n  assign s = z;\n  assign t = x;\n")
    _, m = vet_of(tmp_path, BACK, m=m_text)
    loop(lambda: m.override_net("t", "s", enable="test_en"))


def test_a_call_in_the_parent_reaches_every_port(tmp_path):
    """PL5: `f(q)` reads `y` in its body, so it is not followed."""
    _, m = vet_of(tmp_path, CALL)
    loop(lambda: m.override_net("t", "z", enable="test_en"))


def test_replace_expr_has_the_same_check(tmp_path):
    """PL7."""
    _, m = vet_of(tmp_path, BACK)
    loop(lambda: m.replace_expr("t", "z", waiver="a test"), op="replace_expr")


def test_the_connect_of_a_cell_has_the_same_check(tmp_path):
    """PL7."""
    _, m = vet_of(tmp_path, BACK)
    loop(
        lambda: m.insert_cell_on_net(
            "t", "gate_c", name="u_c", data_in="d_i", data_out="q_o", enable_pin="e_i", enable="test_en",
            connect={"k_i": "z"}, waiver="a test",
        ),
        op="insert_cell_on_net",
    )  # fmt: skip


BUS = (
    "interface bus_if ();\n  logic [7:0] a;\n  logic [7:0] b;\n"
    "  modport slave (input a, output b);\n  modport master (output a, input b);\nendinterface\n"
)
WRITER = (
    "module m (input logic [7:0] x, input logic [7:0] z, bus_if.master r, output logic [7:0] y);\n"
    "  logic [7:0] t;\n  assign t = x;\n  assign y = t;\n  assign r.a = t;\nendmodule\n"
)
READER = "module c (bus_if.slave p, output logic [7:0] q);\n  assign q = p.a;\n  assign p.b = '0;\nendmodule\n"
THROUGH_BUS = (
    "module top (input logic [7:0] x, output logic [7:0] y);\n  bus_if i0 ();\n  logic [7:0] w;\n"
    "  m u0 (.x(x), .z(w), .r(i0.master), .y(y));\n  c c0 (.p(i0.slave), .q(w));\nendmodule\n"
)


def test_a_loop_through_a_modport_member_in_the_parent(tmp_path):
    """PL9: `t` writes `r.a`; in `top`, `c0` reads it as an input member and drives `w`, which is `z`."""
    v = Design(tmp_path / "d", {"bus": BUS, "m": WRITER, "c": READER, "top": THROUGH_BUS}).vet()
    v.punch_port("test_en", "input", to="top.u0", all_instances=True)
    loop(lambda: v.module("m").override_net("t", "z", enable="test_en"))
