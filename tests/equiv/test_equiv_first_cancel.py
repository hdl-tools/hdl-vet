"""The first step: an undefined flop of the gold that logic could cancel (#164, the gold side).

In the first step a state bit of the gold with no partner starts undefined (rule I34), and the gate may
have any value where that undefined value reaches an output. That is right when the output shows the
flop: hardware gives 0 or 1 there, and the gate may give either. It is wrong when the logic of the gold
cancels the flop. Hardware then gives one value, but the solver still sees an undefined value, and the
gate goes free:

    gold:  always_ff @(posedge clk) a <= d;   assign o = a ^ a;     hardware: o is 0
    gate:  always_ff @(posedge clk) c <= c;   assign o = c;         c can start at 1

The pair was "proved". The gate gives 1 where the gold gives 0.

OWNER DECISION (2026-12-05)

- The check gives `error`, not `proved`, when an undefined start value of a flop that only the gold
  has reaches an output through logic that could cancel it.

OWNER DECISION (2026-12-06)

- The check covers only pairs with constraints. In a pair that falls back, every flop of the gold
  starts undefined, and a module with a reset synchroniser falls back: with the check there, the
  example `scope` of the manual gave `error`, and such a module would give `error` for nearly every
  logic edit. A gold that cancels a flop stays a wrong "proved" in a pair that falls back, next to
  the older limit of that mode (a gate that adds a flop of its own).

RULES

I35  Logic that could cancel an undefined bit is one of these on the way from the bit to an output
     port of the gold:
     - two ways from the bit that join again in one cell (`a ^ a`, `a | ~a`, `l ? a : a`,
       `(a & d) | (a & e)`);
     - a cell whose model of an undefined value is not exact: every cell other than a buffer, a
       bitwise not, and, or, xor and xnor, a multiplexer, a reduction, a logic not, and, or, and
       wiring (a slice, a concatenation). An arithmetic cell or a comparison is such a cell
       (`{a, d} > 2'b11` is 0 in hardware).
     The way passes combinational cells. The netlist decides, not the text of the source.
I36  When a bit that starts undefined in the gold reaches an output through such logic, and the first
     step finds no difference, the answer is `error`, not `proved`. The detail says "first state",
     names the cause ("cancel"), and asks for a waiver. A pair that the first step refutes stays
     "refuted".
I37  The bits that count: in a pair with constraints (rule I29), each state bit of the gold with no
     partner. A pair that falls back (rule I17) is not checked (owner decision of 2026-12-06, below).
I38  Nothing else changes. A shared flop is defined, so its logic may cancel (`a ^ a` with `a` on
     both sides is "proved"). A renamed flop that an output shows through exact logic is "proved" as
     before. A bit whose cancelling logic reaches no output does not count.

STATED LIMITS

- The rule follows the netlist and not the logic, as the check of undefined values does. A right
  pair whose gold has such logic on a flop with no partner is an `error` too: a gold `a ^ a` against a
  gate `1'b0`, and a renamed counter that reaches an output through an adder. It needs a waiver.
- In a pair that falls back, a gold that cancels a flop is a wrong "proved" (I37). Pinned by a test.
- Older, found by the review: a flop of the gold with no partner that shows on two outputs, against
  a gate that drives them from two flops of its own, is a wrong "proved". Each output is undefined
  on its own, so the gate's bits are free one by one, although the gold's are equal in hardware.
  It is the limit "Flops are matched by name" of the chapter on limits (a renamed flop with a flop
  of the gate's own on the same outputs). Pinned by a test.
"""

from __future__ import annotations

import pytest

from equiv_designs import run
from hdl_vet import equiv

pytestmark = [pytest.mark.equiv]

needs_yosys = pytest.mark.skipif(not equiv.available(), reason="Yosys (hdl-vet[equiv]) is not installed")

PORTS = "input logic clk, input logic l, input logic d, input logic e, output logic q, output logic o"
GOLD_A = "  logic a;\n  always_ff @(posedge clk) a <= d;\n"  # a flop that only the gold has
GATE_C = "  logic c;\n  always_ff @(posedge clk) c <= c;\n"  # a flop that only the gate has
LOAD = "  logic g;\n  always_ff @(posedge clk or posedge l) if (l) g <= d; else g <= e;\n"  # the fallback


def module(body: str) -> str:
    return f"module m ({PORTS});\n{body}endmodule\n"


def answer(tmp_path, gold: str, gate: str):
    return run(tmp_path, (gold,), (gate,), "m")


def cancel_error(result) -> None:
    assert result.status == "error", result
    assert "first state" in result.detail and "cancel" in result.detail, result


# --- I35, I36: logic that could cancel the undefined flop ------------------------------------------

CANCELS = {
    "xor with itself": "a ^ a",
    "or with its inverse": "a | ~a",
    "mux of equal arms": "l ? a : a",
    "two terms": "(a & d) | (a & ~d)",
}


@needs_yosys
@pytest.mark.parametrize("shape", CANCELS)
def test_a_gold_that_cancels_a_flop_of_its_own_is_never_proved(tmp_path, shape):
    """Yosys folds some shapes to a constant before the proof (measured: all but `a ^ a`), which refutes them."""
    gold = module(GOLD_A + f"  assign o = {CANCELS[shape]};\n  assign q = 1'b0;\n")
    gate = module(GATE_C + "  assign o = c;\n  assign q = 1'b0;\n")
    assert answer(tmp_path, gold, gate).status in ("error", "refuted")


@needs_yosys
def test_a_gold_that_cancels_a_flop_of_its_own_is_an_error(tmp_path):
    """Was a wrong "proved" (test_equiv_first_shared_review.py, issue #164): the gate gives `c`."""
    gold = module(GOLD_A + "  assign o = a ^ a;\n  assign q = 1'b0;\n")
    gate = module(GATE_C + "  assign o = c;\n  assign q = 1'b0;\n")
    cancel_error(answer(tmp_path, gold, gate))


@needs_yosys
def test_a_comparison_that_hardware_decides_is_never_proved(tmp_path):
    """`{a, d} > 2'b11` is 0 for every value of `a`. The comparison is no exact model of an undefined value."""
    gold = module(GOLD_A + "  assign o = {a, d} > 2'b11;\n  assign q = 1'b0;\n")
    gate = module(GATE_C + "  assign o = c;\n  assign q = 1'b0;\n")
    assert answer(tmp_path, gold, gate).status in ("error", "refuted")


@needs_yosys
def test_a_right_pair_with_such_logic_is_an_error_too(tmp_path):
    """Stated limit: the netlist decides, so a gate that gives the 0 of hardware is an error as well."""
    gold = module(GOLD_A + "  assign o = a ^ a;\n  assign q = 1'b0;\n")
    gate = module("  assign o = 1'b0;\n  assign q = 1'b0;\n")
    cancel_error(answer(tmp_path, gold, gate))


@needs_yosys
def test_a_pair_that_the_first_step_refutes_stays_refuted(tmp_path):
    gold = module(GOLD_A + "  assign o = a ^ a;\n  assign q = d;\n")
    gate = module(GATE_C + "  assign o = c;\n  assign q = 1'b0;\n")
    assert answer(tmp_path, gold, gate).status == "refuted"


# --- I37: the fallback -------------------------------------------------------------------------------


@needs_yosys
def test_in_a_fallback_pair_a_gold_that_cancels_a_flop_is_still_proved(tmp_path):
    """Stated limit, a wrong "proved" (I37): the load of a net makes the pair fall back, and it is not checked."""
    gold = module(LOAD + GOLD_A + "  assign o = a ^ a;\n  assign q = g;\n")
    gate = module(LOAD + GOLD_A + GATE_C + "  assign o = c;\n  assign q = g;\n")
    assert answer(tmp_path, gold, gate).status == "proved"


# --- I38: nothing else changes -----------------------------------------------------------------------


@needs_yosys
def test_a_shared_flop_may_cancel(tmp_path):
    gold = module(GOLD_A + "  assign o = a ^ a;\n  assign q = d;\n")
    # the gate must use `a`, or Yosys drops the flop and `a` has no partner (measured by the executor)
    gate = module(GOLD_A + "  assign o = a ^ a;\n  assign q = d;\n")
    assert answer(tmp_path, gold, gate).status == "proved"


@needs_yosys
@pytest.mark.parametrize("show", ["{x}", "~{x}", "^{{{x}, d}}"])
def test_a_renamed_flop_that_an_output_shows_through_exact_logic_is_proved(tmp_path, show):
    gold = module(GOLD_A + f"  assign o = {show.format(x='a')};\n  assign q = d;\n")
    gate = module(
        "  logic b;\n  always_ff @(posedge clk) b <= d;\n" + f"  assign o = {show.format(x='b')};\n  assign q = d;\n"
    )
    assert answer(tmp_path, gold, gate).status == "proved"


@needs_yosys
def test_cancelling_logic_that_reaches_no_output_does_not_count(tmp_path):
    gold = module(GOLD_A + "  logic n;\n  assign n = a ^ a;\n  assign o = d;\n  assign q = e;\n")
    gate = module("  assign o = d;\n  assign q = e;\n")
    assert answer(tmp_path, gold, gate).status == "proved"


@needs_yosys
def test_a_flop_of_the_gold_that_the_gate_splits_into_two_is_still_proved(tmp_path):
    """Stated limit, a wrong "proved": the gold gives (0,0) or (1,1); the gate can start at (1,0)."""
    gold = module(GOLD_A + "  assign o = a;\n  assign q = a;\n")
    gate = module(
        "  (* keep *) logic c1, c2;\n  always_ff @(posedge clk) c1 <= d;\n"
        "  always_ff @(posedge clk) c2 <= (d & l) | (d & ~l);\n  assign o = c1;\n  assign q = c2;\n"
    )
    assert answer(tmp_path, gold, gate).status == "proved"
