"""Findings of the review of phase 7b (#45).

IM6 A value is refused before any run when one of its paths does not start at a name of the module: `$root.top.d`,
    `$unit::d`, or a scoped name. The walk reads names, and such a path names none, so a loop through it would go
    unseen. The message starts with the operation and the module. Found on 2026-12-23: once the width of a member
    path could be found, `override_net("c", "$root.top.d")` with `assign d = c;` gave a wrong "proved".
IM7 A member of an interface instance of the module, or a net in a generate block of the module, that a
    hierarchical name from outside the module writes counts as driven by every name, as a plain net does. A value
    that reads it is refused with "loop" at the call, whatever the write reads. Found on 2026-12-23:
    `assign top.u.i0.a = top.u.n;` in a sibling passed the loop check, and only the sign-off refused it. Found on
    2026-12-24: judging such a write by what it reads took a name of the writer (its own `i0`) for a name of the
    module, so a loop through it passed. This over-refuses: a constant write is refused too.
"""

from __future__ import annotations

import pytest

from hdl_vet.ops.common import VetError
from interface_wrap import BUS
from override_design import Design

TOP = (
    "module top (input logic [7:0] a0, output logic [7:0] y0);\n  logic [7:0] c, d;\n  assign c = a0;\n"
    "  assign d = c;\n  assign y0 = d;\nendmodule\n"
)
CELL = (
    "module gate_c (input logic [7:0] d_i, input logic e_i, input logic [7:0] k_i, output logic [7:0] q_o);\n"
    "  assign q_o = e_i ? k_i : d_i;\nendmodule\n"
)
PATHS = ["$root.top.d", "a0 ^ $root.top.d", "$root.top.d[3:0]", "$unit::d"]


def vet_of(tmp_path):
    v = Design(tmp_path / "d", {"top": TOP, "gate_c": CELL}).vet()
    v.module("top").add_port("test_en", "input")
    return v


@pytest.mark.parametrize("value", PATHS)
def test_override_net_refuses_a_path_that_names_no_signal_of_the_module(tmp_path, value):
    """IM6."""
    v = vet_of(tmp_path)
    with pytest.raises(VetError) as e:
        v.module("top").override_net("c", value, enable="test_en")
    assert str(e.value).startswith("override_net top: "), e.value


@pytest.mark.parametrize("value", PATHS)
def test_replace_expr_refuses_a_path_that_names_no_signal_of_the_module(tmp_path, value):
    """IM6."""
    v = vet_of(tmp_path)
    with pytest.raises(VetError) as e:
        v.module("top").replace_expr("c", value, waiver="a test")
    assert str(e.value).startswith("replace_expr top: "), e.value


@pytest.mark.parametrize("value", PATHS)
def test_the_connect_of_a_cell_refuses_a_path_that_names_no_signal_of_the_module(tmp_path, value):
    """IM6."""
    v = vet_of(tmp_path)
    with pytest.raises(VetError) as e:
        v.module("top").insert_cell_on_net(
            "c", "gate_c", name="u_c", data_in="d_i", data_out="q_o", enable_pin="e_i", enable="test_en",
            connect={"k_i": value}, waiver="a test",
        )  # fmt: skip
    assert str(e.value).startswith("insert_cell_on_net top: "), e.value


OWN = (
    "module m (input logic [7:0] x, output logic [7:0] y);\n  bus_if #(.W(8)) i0 ();\n  logic [7:0] t, n, w;\n"
    "  assign t = x;\n  assign n = t;\n  assign w = i0.a;\n  assign y = w ^ n;\nendmodule\n"
)
WRITER = "module s ();\n  assign top.u.i0.a = top.u.n;\nendmodule\n"
WRITERS = {
    "reads the net": WRITER,
    "own instance of the same name": (
        "module s ();\n  bus_if #(.W(8)) i0 ();\n  assign i0.b = top.u.n;\n  assign top.u.i0.a = i0.b;\nendmodule\n"
    ),
    "a constant": "module s ();\n  assign top.u.i0.a = 8'h5a;\nendmodule\n",
}
OWN_TOP = "module top (input logic [7:0] x, output logic [7:0] y);\n  m u (.x(x), .y(y));\n  s u_s ();\nendmodule\n"
CALLS = {
    "override_net": lambda m, value: m.override_net("t", value, enable="test_en"),
    "replace_expr": lambda m, value: m.replace_expr("t", value, waiver="a test"),
}


def own_vet(tmp_path, writer):
    files = {"bus": BUS, "m": OWN, "top": OWN_TOP if writer else OWN_TOP.replace("  s u_s ();\n", "")}
    if writer:
        files["s"] = writer
    v = Design(tmp_path / "d", files).vet()
    v.module("m").add_port("test_en", "input")
    return v


@pytest.mark.parametrize("op", sorted(CALLS))
@pytest.mark.parametrize("value", ["w", "i0.a"])
@pytest.mark.parametrize("writer", sorted(WRITERS))
def test_a_member_written_from_outside_carries_the_loop(tmp_path, op, value, writer):
    """IM7."""
    v = own_vet(tmp_path, WRITERS[writer])
    with pytest.raises(VetError) as e:
        CALLS[op](v.module("m"), value)
    assert str(e.value).startswith(f"{op} m: "), e.value
    assert "loop" in str(e.value), e.value


@pytest.mark.parametrize("op", sorted(CALLS))
def test_a_member_with_no_outside_writer_is_taken(tmp_path, op):
    """IM7: the control. Without the write from outside, nothing closes a loop."""
    v = own_vet(tmp_path, None)
    CALLS[op](v.module("m"), "i0.a")


def test_a_generate_net_written_from_outside_carries_the_loop(tmp_path):
    """IM7: a net in a generate block of the module, written from outside."""
    m = OWN.replace("  assign w = i0.a;", "  if (1) begin : g\n    logic [7:0] z;\n  end\n  assign w = g.z;")
    files = {"bus": BUS, "m": m, "top": OWN_TOP, "s": "module s ();\n  assign top.u.g.z = top.u.n;\nendmodule\n"}
    v = Design(tmp_path / "d", files).vet()
    v.module("m").add_port("test_en", "input")
    with pytest.raises(VetError) as e:
        v.module("m").override_net("t", "w", enable="test_en")
    assert str(e.value).startswith("override_net m: "), e.value
    assert "loop" in str(e.value), e.value
