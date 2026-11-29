"""A register that is split over several cells: what the review found (#168).

The review of rules I21 to I25 (test_equiv_first_groups.py) found a wrong "proved" that the change
itself made. Rule I24 took the largest net of whole cells as the flop. A net that only one side
has, and that puts two flops side by side, then became the flop of that side:

    both:  always_ff @(posedge clk) v <= d;   always_ff @(posedge clk) w <= e;
    gold:  assign q = w ^ v;
    gate:  logic [1:0] dbg;  assign dbg = {v, w};          a debug net, nothing reads it
           always_ff @(posedge clk) a <= a;  assign q = w ^ v ^ a;

The gate had the one flop `dbg`, the gold had `v` and `w`, no name matched, every flop started
undefined, the output of the gold was undefined and so free, and the flop `a` of the gate was not
seen. The same with the net in the gold, and with a net `{a, w}` that the edit itself adds.
Before I21 the net was ignored and the pair was "refuted".

What a side calls its nets must not decide how its flops are cut. So the flops are no longer cut
into nets at all:

RULES (they replace I21 and I24; I22, I23 and I25 hold with "bit" for "flop")

I26  State bits are paired one by one. A state bit of the gold and a state bit of the gate are
     partners when some public net with the same name and the same width holds them at the same
     position on both sides. Every such net counts: the net of one cell, the net of a whole
     register, an alias. A net that only one side has pairs nothing, and it changes nothing.
I27  Partners are shared when both have the same kind (rule I16) and the control of every reset
     among them is made of inputs alone. They start with one shared, defined value.
I28  When the names give one state bit two different partners, the pair is other state: the
     fallback of I17.
I29  A state bit with no partner starts undefined when its cell has no asynchronous pin. It needs
     a public net that holds it to be told so; a bit that no usable net holds is other state
     (I17). A bit with no partner and with a reset is free in the gate and other state in the
     gold (I20).

STATED LIMITS

- I28: an edit that gives two flops of the gold the names of each other's bits in some net falls
  back, with the limit of the fallback.
- Partners of another kind are not shared. The second review found what that costs: a gate that
  gives a flop of the gold an asynchronous reset (one that is never active, so the induction is
  content) and also adds a flop of its own to the same output is a wrong "proved". The flop of
  the gold has no partner of its kind, starts undefined, and so the output of the gold is
  undefined and free. `main` had this before this part. Pinned by a test, and noted on issue
  #164, which collects the cases where an undefined value of the gold hides the gate.
"""

from __future__ import annotations

import pytest

from equiv_designs import run
from hdl_vet import equiv

pytestmark = [pytest.mark.equiv]

needs_yosys = pytest.mark.skipif(not equiv.available(), reason="Yosys (hdl-vet[equiv]) is not installed")

PORTS = "input logic clk, input logic l, input logic d, input logic e, output logic q, output logic o"
FLOPS = "  logic v, w;\n  always_ff @(posedge clk) v <= d;\n  always_ff @(posedge clk) w <= e;\n"
OWN = "  logic a;\n  always_ff @(posedge clk) a <= a;\n"
DEBUG = "  logic [1:0] dbg;\n  assign dbg = {v, w};\n"
TAIL = "  assign o = d;\n"
WORDS = (
    "  logic [1:0][3:0] r;\n"
    "  always_ff @(posedge clk) begin\n    r[0] <= {d, e, d, e};\n    if (e) r[1] <= r[0];\n  end\n"
)


def module(body: str) -> str:
    return f"module m ({PORTS});\n{body}endmodule\n"


def answer(tmp_path, gold: str, gate: str):
    return run(tmp_path, (gold,), (gate,), "m")


def refuted_in_the_first_state(result) -> None:
    assert result.status == "refuted", result
    assert "first state" in result.detail, result


GOLD = module(FLOPS + "  assign q = w ^ v;\n" + TAIL)
HOLE = FLOPS + OWN + "  assign q = w ^ v ^ a;\n" + TAIL

# --- I26: a net that one side has alone changes nothing ---------------------------------------------


@needs_yosys
def test_the_hole_with_no_net_around_it_is_refuted(tmp_path):
    refuted_in_the_first_state(answer(tmp_path, GOLD, module(HOLE)))


@needs_yosys
def test_a_net_of_two_flops_in_the_gate_does_not_hide_the_hole(tmp_path):
    refuted_in_the_first_state(answer(tmp_path, GOLD, module(HOLE + DEBUG)))


@needs_yosys
def test_a_net_of_two_flops_in_the_gold_does_not_hide_the_hole(tmp_path):
    gold = module(FLOPS + DEBUG + "  assign q = w ^ v;\n" + TAIL)
    refuted_in_the_first_state(answer(tmp_path, gold, module(HOLE)))


@needs_yosys
def test_a_net_of_the_new_flop_and_an_old_one_does_not_hide_the_hole(tmp_path):
    gate = module(HOLE + "  logic [1:0] dbg;\n  assign dbg = {a, w};\n")
    refuted_in_the_first_state(answer(tmp_path, GOLD, gate))


@needs_yosys
@pytest.mark.parametrize("net", [DEBUG, "  logic [2:0] wide;\n  assign wide = {v, d, w};\n"])
def test_such_a_net_on_one_side_of_the_same_logic_is_proved(tmp_path, net):
    assert answer(tmp_path, GOLD, module(FLOPS + net + "  assign q = w ^ v;\n" + TAIL)).status == "proved"


# --- I26: every common name pairs bits --------------------------------------------------------------

EACH = "  logic [3:0] lo, hi;\n  assign lo = r[0];\n  assign hi = r[1];\n"


@needs_yosys
def test_names_for_each_word_on_one_side_do_not_hide_the_hole(tmp_path):
    gold = module(WORDS + "  assign q = ^r;\n" + TAIL)
    assert answer(tmp_path, gold, module(WORDS + EACH + "  assign q = ^lo ^ ^hi;\n" + TAIL)).status == "proved"
    gate = module(WORDS + EACH + OWN + "  assign q = ^lo ^ ^hi ^ a;\n" + TAIL)
    refuted_in_the_first_state(answer(tmp_path, gold, gate))


@needs_yosys
def test_a_register_known_as_a_whole_on_one_side_and_by_words_on_the_other(tmp_path):
    """The two sides have the name `r` in common, and that is enough."""
    gold = module(WORDS + EACH + "  assign q = ^lo ^ ^hi;\n" + TAIL)
    gate = module(WORDS + OWN + "  assign q = ^r ^ a;\n" + TAIL)
    refuted_in_the_first_state(answer(tmp_path, gold, gate))


# --- the stated limit of partners of another kind ---------------------------------------------------

NEVER = "  logic trst;\n  assign trst = 1'b0;\n"
WITH_RESET = (
    "  logic v, w;\n"
    "  always_ff @(posedge clk or posedge trst) if (trst) v <= 1'b0; else v <= d;\n"
    "  always_ff @(posedge clk or posedge trst) if (trst) w <= 1'b0; else w <= e;\n"
)


@needs_yosys
def test_a_reset_that_the_gate_adds_to_a_flop_hides_a_hole_on_its_output(tmp_path):
    """Stated limit, a wrong "proved". When this test fails because the pair is refuted, the limit is gone."""
    gate = module(NEVER + WITH_RESET + OWN + "  assign q = w ^ v ^ a;\n" + TAIL)
    assert answer(tmp_path, GOLD, gate).status == "proved"


@needs_yosys
def test_the_same_hole_on_another_output_is_refuted(tmp_path):
    gold = module(FLOPS + "  assign q = w ^ v;\n  assign o = 1'b0;\n")
    gate = module(NEVER + WITH_RESET + OWN + "  assign q = w ^ v;\n  assign o = a;\n")
    refuted_in_the_first_state(answer(tmp_path, gold, gate))
