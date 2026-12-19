"""Stated limits of the comparison that had no test (#106, stage 9).

Each test pins one item of the chapter on limits that was `open`. A test that fails means that the
limit is gone or is stated wrongly, and the chapter has to change with it.

S1  An interface port gives "error" (item "What the check cannot model").
S2  The first step starts every flop undefined when a net of the design has a name that starts with
    `hv_first_`, or when the gold has a flop with an asynchronous reset that the gate does not have
    under that name (item "More that makes the first step start undefined"). It shows as the limit
    of that mode: a gate that adds a flop of its own to an output that the gold takes from a flop is
    "proved". The flop must be on no output: a net of the same name on both sides makes a partner.
S3  The check of undefined values follows the netlist (item "Limits of that check"): an undefined
    value that cancels (`u ^ u`) still gives "error".
S4  A select whose index stays in range by its logic still gives "error" when the width allows more
    (item "A select that leaves its range").
S5  A combinational loop that nothing reads is not reported (item "What the loop check does not see").
S6  A rewrite that keeps the name of an internal signal but changes what it carries is "refuted",
    although the module computes the same (item "Renamed registers").
S7  A change of the order of the fields of a struct port is "refuted": the bits of the port move.
    The chapter said "proved" until this stage (item "Changes that the proof does not see").
S8  A module with a raw splice is judged as a whole: a harmless splice beside a connection that
    changes the behaviour makes the module "refuted" (item "Logic of a raw edit").
S9  The limits of the engine hold for a splice: a splice that adds a flop on another clock is
    "refuted" (same item). It was an "error" until #50.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from equiv_designs import run
from hdl_vet import equiv
from override_design import Design, records

pytestmark = [pytest.mark.equiv]

needs_yosys = pytest.mark.skipif(not equiv.available(), reason="Yosys (hdl-vet[equiv]) is not installed")

# --- S1 ----------------------------------------------------------------------------------------------

IFC = "interface ifc;\n  logic v;\nendinterface\n"


def with_ifc(o: str) -> str:
    return f"module m (ifc i, input logic a, output logic o);\n  assign o = {o};\nendmodule\n"


@needs_yosys
def test_an_interface_port_is_an_error(tmp_path):
    result = run(tmp_path, (IFC, with_ifc("a")), (IFC, with_ifc("a & 1'b1")), "m")
    assert result.status == "error", result


# --- S2 ----------------------------------------------------------------------------------------------

PORTS = "input logic clk, input logic rst_n, input logic d, output logic q, output logic o"
SHARED = "  logic h;\n  always_ff @(posedge clk) h <= d;\n"
OWN = "  logic a;\n  always_ff @(posedge clk) a <= a;\n"


def module(body: str) -> str:
    return f"module m ({PORTS});\n{body}endmodule\n"


def first_step_falls_back(tmp_path, gold_extra: str, gate_extra: str):
    """The gate adds its own flop `a` to `o`; in a pair with constraints the first step refutes that."""
    gold = module(SHARED + gold_extra + "  assign o = h;\n")
    gate = module(SHARED + gate_extra + OWN + "  assign o = h ^ a;\n")
    return run(tmp_path, (gold,), (gate,), "m")


@needs_yosys
def test_the_hole_is_refuted_in_a_pair_with_constraints(tmp_path):
    """The other side: without the cases below, the first step sees the flop of the gate."""
    plain = "  assign q = d;\n"
    assert first_step_falls_back(tmp_path, plain, plain).status == "refuted"


@needs_yosys
def test_a_net_named_hv_first_makes_the_first_step_start_undefined(tmp_path):
    named = "  logic hv_first_x;\n  assign hv_first_x = d;\n  assign q = hv_first_x;\n"
    assert first_step_falls_back(tmp_path, named, named).status == "proved"


@needs_yosys
def test_a_reset_flop_of_the_gold_with_no_partner_makes_the_first_step_start_undefined(tmp_path):
    """The flop `r` is on no output: a net of the same name on both sides (such as `q`) would make a partner."""
    reset = "  (* keep *) logic r;\n  always_ff @(posedge clk or negedge rst_n) if (!rst_n) r <= 1'b0; else r <= d;\n"
    assert first_step_falls_back(tmp_path, reset + "  assign q = d;\n", "  assign q = d;\n").status == "proved"


# --- S3, S4: the check of undefined values ---------------------------------------------------------

CHILD = (
    "module child (input logic clk_i, input logic en_i, output logic q_o);\n"
    "  always_ff @(posedge clk_i) q_o <= en_i;\n"
    "endmodule\n"
)
TOP = (
    "module top (input logic clk_i, input logic a_i, output logic q_o, output logic y_o);\n"
    "  mid u_m (.clk_i(clk_i), .a_i(a_i), .q_o(q_o), .y_o(y_o));\n"
    "endmodule\n"
)
HEAD = "module mid (input logic clk_i, input logic a_i, output logic q_o, output logic y_o);\n"
U_C = "  child u_c (.clk_i(clk_i), .en_i(a_i), .q_o(q_o));\n"
CANCEL = HEAD + "  logic u;\n" + U_C + "  assign y_o = a_i ^ (u ^ u);\nendmodule\n"
# `i` is 0 or 1 by its logic, and `v` has bits 0 to 2; the width of `i` allows 3.
KEPT = HEAD + (
    "  logic [2:0] v;\n  logic [1:0] i;\n  logic r;\n  always_ff @(posedge clk_i) r <= a_i;\n"
    "  assign v = {a_i, a_i, ~a_i};\n  assign i = {a_i & r, a_i & ~r};\n"
    + U_C
    + "  assign y_o = v[i +: 1];\nendmodule\n"
)


def build(tmp_path: Path, mid: str) -> Design:
    return Design(tmp_path / "design", {"child": CHILD, "mid": mid, "top": TOP})


@needs_yosys
@pytest.mark.parametrize(
    ("mid", "old", "new"),
    [
        (CANCEL, b"assign y_o = a_i ^ (u ^ u);", b"assign y_o = a_i ^ (u ^ u) ^ 1'b0;"),
        (KEPT, b"assign y_o = v[i +: 1];", b"assign y_o = v[i +: 1] & 1'b1;"),
    ],
    ids=["a-value-that-cancels", "a-select-in-range-by-its-logic"],
)
def test_the_check_of_undefined_values_follows_the_netlist(tmp_path, mid, old, new):
    design = build(tmp_path, mid)
    vet = design.vet()
    design.replace(vet, "mid", old, new)
    result = vet.finish()
    (record,) = result.equivalence
    assert record.status == "error", record
    assert not result.ok


# --- S5, S6, S7 ----------------------------------------------------------------------------------------

SIMPLE = "input logic clk, input logic a, input logic b, output logic o"


def simple(body: str) -> str:
    return f"module m ({SIMPLE});\n{body}endmodule\n"


@needs_yosys
def test_a_loop_that_nothing_reads_is_not_reported(tmp_path):
    loop = "  logic x, y;\n  assign x = y & a;\n  assign y = x | b;\n"
    gold = simple("  assign o = a;\n")
    gate = simple(loop + "  assign o = a;\n")
    result = run(tmp_path, (gold,), (gate,), "m")
    assert result.status == "proved", result


@needs_yosys
def test_a_rewrite_that_keeps_a_name_but_changes_what_it_carries_is_refuted(tmp_path):
    gold = simple("  logic t, r;\n  assign t = a;\n  always_ff @(posedge clk) r <= t;\n  assign o = r;\n")
    gate = simple("  logic t, r;\n  assign t = ~a;\n  always_ff @(posedge clk) r <= ~t;\n  assign o = r;\n")
    result = run(tmp_path, (gold,), (gate,), "m")
    assert result.status == "refuted", result


PKG = "package sp;\n  typedef struct packed {{ logic {f1}; logic {f2}; }} s_t;\nendpackage\n"


def with_struct(first: str, second: str) -> tuple[str, str]:
    body = (
        "module m (input sp::s_t s, output logic o, output logic p);\n  assign o = s.x;\n  assign p = s.y;\nendmodule\n"
    )
    return PKG.format(f1=first, f2=second), body


@needs_yosys
def test_a_change_of_the_order_of_the_fields_of_a_struct_port_is_refuted(tmp_path):
    """The manual said "proved" until stage 9: the bits of the port move, and the proof sees that."""
    result = run(tmp_path, with_struct("x", "y"), with_struct("y", "x"), "m")
    assert result.status == "refuted", result


# --- S8, S9: a raw splice -------------------------------------------------------------------------------

SAME = (b"assign rst_o    = rst_sync_n;", b"assign rst_o    = rst_sync_n & 1'b1;")


@needs_yosys
def test_a_module_with_a_raw_splice_is_judged_as_a_whole(tmp_path):
    design = Design(tmp_path / "design")
    vet = design.vet()
    design.replace(vet, "core", *SAME)
    vet.module("core").instance("u_timer").connect("en_i", "en_i[1]", was="en_i[0]")
    assert records(vet.finish()) == [("core", "refuted")]


@needs_yosys
def test_a_splice_that_adds_a_clock_is_refuted(tmp_path):
    design = Design(tmp_path / "design")
    vet = design.vet()
    second = (
        b"(* keep *) logic z;\n  always_ff @(posedge rst_ni) z <= rst_sync_n;\n"
        b"  assign rst_o    = rst_sync_n | (z & 1'b0);"
    )
    design.replace(vet, "core", SAME[0], second)
    result = vet.finish()
    assert records(result) == [("core", "refuted")]
    assert "the clocks differ" in result.equivalence[0].detail, result.report()
