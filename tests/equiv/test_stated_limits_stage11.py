"""Stated limits of the comparison that had no test (#106, stage 11).

Each test pins one item of the chapter on limits that was `open`. A test that fails means that the
limit is gone or is stated wrongly, and the chapter has to change with it.

U1  A flop with an asynchronous load of a net is not shared, and neither is a flop whose
    asynchronous reset comes from another flop (item "Flops that cannot be shared"). With such a flop
    on both sides, the first step starts every flop undefined. It shows as the limit of that mode: a
    gate that adds a flop of its own to an output that the gold takes from a flop is "proved".
U2  Two net names can give one bit of a flop two different partners (item "Names that disagree"):
    the gold reads its flop `r` also as `x`, and the gate has two flops `r` and `x`. The first step
    then starts every flop undefined, with the same hole as in U1.
U3  The first step leaves out a specify block and a `$display`: with them, it still refutes the hole
    of U1. Another cell that it cannot model, such as a `cover`, makes the answer "error" (item
    "The cost of the first step"). The time limit is tested in tests/equiv/test_equiv.py; the
    4 seconds that the item names are not.
"""

from __future__ import annotations

import pytest

from equiv_designs import run
from hdl_vet import equiv

pytestmark = [pytest.mark.equiv]

needs_yosys = pytest.mark.skipif(not equiv.available(), reason="Yosys (hdl-vet[equiv]) is not installed")

PORTS = "input logic clk, input logic rst_n, input logic d, input logic l, input logic e, output logic o"
SHARED = "  logic h;\n  always_ff @(posedge clk) h <= d;\n"
OWN = "  logic a;\n  always_ff @(posedge clk) a <= a;\n"


def module(body: str) -> str:
    return f"module m ({PORTS});\n{body}endmodule\n"


def with_own_flop(tmp_path, extra: str):
    """The gate adds its own flop `a` to `o`; in a pair with constraints the first step refutes that."""
    gold = module(SHARED + extra + "  assign o = h;\n")
    gate = module(SHARED + extra + OWN + "  assign o = h ^ a;\n")
    return run(tmp_path, (gold,), (gate,), "m")


# The flop `r` is on no output, so that the shape of the outputs stays the same for every case.
PLAIN = "  (* keep *) logic r;\n  always_ff @(posedge clk) r <= d;\n"
PORT = "  (* keep *) logic r;\n  always_ff @(posedge clk or negedge rst_n) if (!rst_n) r <= 1'b0; else r <= d;\n"
LOAD = "  (* keep *) logic r;\n  always_ff @(posedge clk or posedge l) if (l) r <= e; else r <= d;\n"
SYNC = (
    "  logic s;\n  always_ff @(posedge clk or negedge rst_n) if (!rst_n) s <= 1'b0; else s <= 1'b1;\n"
    "  (* keep *) logic r;\n  always_ff @(posedge clk or negedge s) if (!s) r <= 1'b0; else r <= d;\n"
)


@needs_yosys
@pytest.mark.parametrize("extra", ["", PLAIN, PORT], ids=["none", "a-plain-flop", "reset-from-a-port"])
def test_the_hole_is_refuted_with_flops_that_are_shared(tmp_path, extra):
    """The other side: with plain flops only, the first step sees the flop of the gate."""
    assert with_own_flop(tmp_path, extra).status == "refuted"


@needs_yosys
@pytest.mark.parametrize("extra", [LOAD, SYNC], ids=["asynchronous-load", "reset-from-a-flop"])
def test_a_flop_that_cannot_be_shared_makes_the_first_step_start_undefined(tmp_path, extra):
    result = with_own_flop(tmp_path, extra)
    assert result.status == "proved", result


# --- U2 ---------------------------------------------------------------------------------------------

TWO_PORTS = "input logic clk, input logic d, output logic o, output logic p"
ONE = "  (* keep *) logic r, x;\n  always_ff @(posedge clk) r <= d;\n  assign x = r;\n  assign p = x;\n"
TWO = (
    "  (* keep *) logic r, x;\n  always_ff @(posedge clk) r <= d;\n"
    "  always_ff @(posedge clk) x <= d;\n  assign p = x;\n"
)


def named(body: str) -> str:
    return f"module m ({TWO_PORTS});\n{SHARED}{body}endmodule\n"


@needs_yosys
@pytest.mark.parametrize(("gate_flops", "status"), [(ONE, "refuted"), (TWO, "proved")], ids=["agree", "disagree"])
def test_names_that_disagree_make_the_first_step_start_undefined(tmp_path, gate_flops, status):
    gold = named(ONE + "  assign o = h;\n")
    gate = named(gate_flops + OWN + "  assign o = h ^ a;\n")
    result = run(tmp_path, (gold,), (gate,), "m")
    assert result.status == status, result


# --- U3 ---------------------------------------------------------------------------------------------

SPECIFY = "  specify\n    (d => o) = 1;\n  endspecify\n"
DISPLAY = '  always_ff @(posedge clk) $display("h=%b", h);\n'
COVER = "  always_ff @(posedge clk) cover (h);\n"


@needs_yosys
@pytest.mark.parametrize("extra", [SPECIFY, DISPLAY], ids=["specify", "display"])
def test_the_first_step_leaves_out_what_is_no_logic(tmp_path, extra):
    result = with_own_flop(tmp_path, extra)
    assert result.status == "refuted", result
    assert "first state" in result.detail, result


@needs_yosys
def test_another_cell_that_the_first_step_cannot_model_is_an_error(tmp_path):
    result = with_own_flop(tmp_path, COVER)
    assert result.status == "error", result
    assert "$cover" in result.detail, result
