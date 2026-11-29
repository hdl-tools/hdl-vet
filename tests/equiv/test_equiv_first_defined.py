"""The first step: a flop that only the gate has starts with every defined value (#164).

The first step started a flop that only the gate has undefined. An undefined value stands for
"0 or 1, not known", but the solver treats it as a value of its own, and that gave wrong answers
on both sides:

    assign o = (c === 1'b0);      c a flop of the gate alone: `x === 0` is 0, a defined value, so
                                  the gate was equal to a gold of 0, although c can start at 0
    assign q = (a ^ a) | d;       a ^ a is 0 in hardware and undefined for the solver, so the gate
                                  was "refuted" against d although it is right

Measured on 2026-11-29 on the whole suite: with such a flop told to be defined, with any value,
five tests change their answer, and each of the five pinned one of these wrong answers. Nothing
else changes.

Owner decision of 2026-11-29: build it.

RULES

I30  In the first step a state bit with no asynchronous pin that only the gate has (rule I29: no
     partner) starts with a defined value, and every value is looked at: 0 and 1. It does not
     start undefined.
I31  So a gate that reads such a flop with `===`, `!==` or a `casez` gets no answer from an
     undefined value that hardware cannot give: `(c === 1'b0)` against 0 is "refuted".
I32  And a value of such a flop that cancels is defined: `(a ^ a) | d`, a mux of gates with equal
     arms, and `a | ~a` are "proved" against what they are equal to.
I33  The holes stay refuted: a flop of the gate alone that shows at an output is "refuted" against
     the constant 0 and against the constant 1, and beside a shared flop.
I34  The gold does not change: a bit that only the gold has still starts undefined, and the gate
     may have any value where it shows (rule I10).

STATED LIMITS

- The fallback (rule I17) starts every flop undefined, also those of the gate. In a pair that
  falls back, the two shapes above have their old answers.
- A flop of the gate alone that has an asynchronous reset was free already (rule I29) and stays
  so.
- Two shapes of issue #164 come from the gold and are not touched: a gold that cancels an
  undefined flop, and a flop of the gold with no partner of its kind. Both stay pinned as a wrong
  "proved" in test_equiv_first_shared_review.py and test_equiv_first_groups_review.py.
- The review of this rule found a right pair that it refutes: a flop that is renamed between
  the two sides and is read with `===` on both. The flop of the gold has no partner and starts
  undefined, so `(b === 1'b0)` is a defined 0 there. The flop of the gate is defined, and the
  solver finds the value for which the gate gives 1. The pair was "proved" before. With the same
  name on both sides the flop is shared and the pair is "proved". Pinned by a test.
"""

from __future__ import annotations

import pytest

from equiv_designs import run
from hdl_vet import equiv

pytestmark = [pytest.mark.equiv]

needs_yosys = pytest.mark.skipif(not equiv.available(), reason="Yosys (hdl-vet[equiv]) is not installed")

PORTS = "input logic clk, input logic l, input logic d, input logic e, output logic q, output logic o"
OWN = "  logic a;\n  always_ff @(posedge clk) a <= a;\n"
SHARED = "  logic g;\n  always_ff @(posedge clk) g <= e;\n"


def module(body: str) -> str:
    return f"module m ({PORTS});\n{body}endmodule\n"


def answer(tmp_path, gold: str, gate: str):
    return run(tmp_path, (gold,), (gate,), "m")


def refuted_in_the_first_state(result) -> None:
    assert result.status == "refuted", result
    assert "first state" in result.detail, result


def pair(gold_o: str, gate_o: str, more: str = "") -> tuple[str, str]:
    gold = module(SHARED + more + f"  assign q = g;\n  assign o = {gold_o};\n")
    gate = module(SHARED + more + OWN + f"  assign q = g;\n  assign o = {gate_o};\n")
    return gold, gate


# --- I31: an undefined value that hardware cannot give ----------------------------------------------


@needs_yosys
@pytest.mark.parametrize(
    ("gold_o", "gate_o"),
    [("1'b0", "(a === 1'b0)"), ("1'b1", "(a !== 1'b0)"), ("1'b0", "(a === 1'b1)")],
)
def test_an_operator_that_sees_an_undefined_value_does_not_hide_the_flop(tmp_path, gold_o, gate_o):
    refuted_in_the_first_state(answer(tmp_path, *pair(gold_o, gate_o)))


@needs_yosys
def test_a_casez_on_the_flop_does_not_hide_it(tmp_path):
    more = "  logic z;\n  always_comb casez (a)\n    1'b1: z = 1'b1;\n    default: z = 1'b0;\n  endcase\n"
    gold = module(SHARED + "  assign q = g;\n  assign o = 1'b0;\n")
    gate = module(SHARED + OWN + more + "  assign q = g;\n  assign o = z;\n")
    refuted_in_the_first_state(answer(tmp_path, gold, gate))


# --- I32: a value that cancels ----------------------------------------------------------------------


@needs_yosys
@pytest.mark.parametrize(
    ("gold_o", "gate_o"),
    [
        ("d", "(a ^ a) | d"),
        ("d", "(a & d) | (~a & d)"),
        ("1'b1", "a | ~a"),
        ("1'b0", "a & ~a | 1'b0"),
        ("d", "a ? d : d"),
        # The flop is never undefined, so the comparison with x is false and the gate is `d`.
        ("d", "(a === 1'bx) ? ~d : d"),
    ],
)
def test_a_value_of_the_flop_that_cancels_is_proved(tmp_path, gold_o, gate_o):
    result = answer(tmp_path, *pair(gold_o, gate_o))
    assert result.status == "proved", result


# --- I33: the holes ---------------------------------------------------------------------------------


@needs_yosys
@pytest.mark.parametrize(
    ("gold_o", "gate_o"), [("1'b0", "a"), ("1'b1", "a"), ("d", "d ^ a"), ("d", "d | a"), ("d", "d & a")]
)
def test_a_flop_of_the_gate_alone_at_an_output_is_refuted(tmp_path, gold_o, gate_o):
    # The induction refutes `d | a` and `d & a` before the first step is run, with another detail.
    assert answer(tmp_path, *pair(gold_o, gate_o)).status == "refuted"


@needs_yosys
def test_a_flop_of_the_gate_alone_beside_a_shared_flop_is_refuted(tmp_path):
    gold = module(SHARED + "  assign q = g;\n  assign o = d;\n")
    gate = module(SHARED + OWN + "  assign q = g ^ a;\n  assign o = d;\n")
    refuted_in_the_first_state(answer(tmp_path, gold, gate))


@needs_yosys
def test_a_vector_of_the_gate_alone_is_looked_at_bit_by_bit(tmp_path):
    more = "  logic [3:0] n;\n  always_ff @(posedge clk) n <= n;\n"
    gold = module(SHARED + "  assign q = g;\n  assign o = 1'b0;\n")
    gate = module(SHARED + more + "  assign q = g;\n  assign o = (n == 4'd9);\n")
    refuted_in_the_first_state(answer(tmp_path, gold, gate))


# --- I34: the gold does not change ------------------------------------------------------------------


@needs_yosys
def test_a_flop_of_the_gold_alone_still_leaves_the_gate_free(tmp_path):
    gold = module(SHARED + OWN + "  assign q = g;\n  assign o = a;\n")
    gate = module(SHARED + "  assign q = g;\n  assign o = 1'b0;\n")
    assert answer(tmp_path, gold, gate).status == "proved"


@needs_yosys
def test_a_renamed_flop_is_still_proved(tmp_path):
    gold = module(SHARED + "  logic r;\n  always_ff @(posedge clk) r <= d;\n  assign q = g;\n  assign o = r;\n")
    gate = module(SHARED + "  logic s;\n  always_ff @(posedge clk) s <= d;\n  assign q = g;\n  assign o = s;\n")
    assert answer(tmp_path, gold, gate).status == "proved"


# --- the stated limit of the fallback ---------------------------------------------------------------

LOAD = "  logic k;\n  always_ff @(posedge clk or posedge l) if (l) k <= d; else k <= e;\n"


@needs_yosys
def test_in_a_fallback_pair_the_old_answers_hold(tmp_path):
    """Stated limit: a flop that loads a net makes the pair fall back, and every flop starts undefined."""
    gold = module(SHARED + LOAD + "  assign q = g ^ k;\n  assign o = d;\n")
    gate = module(SHARED + LOAD + OWN + "  assign q = g ^ k;\n  assign o = (a ^ a) | d;\n")
    refuted_in_the_first_state(answer(tmp_path, gold, gate))


@needs_yosys
def test_in_a_fallback_pair_a_case_equality_hides_the_flop(tmp_path):
    """Stated limit, a wrong "proved": in the fallback the flop of the gate starts undefined, and `x === 0` is 0."""
    gold = module(SHARED + LOAD + "  assign q = g ^ k;\n  assign o = 1'b0;\n")
    gate = module(SHARED + LOAD + OWN + "  assign q = g ^ k;\n  assign o = (a === 1'b0);\n")
    assert answer(tmp_path, gold, gate).status == "proved"


# --- the stated limit of a renamed flop that is read with === ---------------------------------------


def renamed(name: str) -> str:
    return module(
        SHARED + f"  logic {name};\n  always_ff @(posedge clk) {name} <= {name};\n"
        f"  assign q = g;\n  assign o = ({name} === 1'b0);\n"
    )


@needs_yosys
def test_a_renamed_flop_that_is_read_with_case_equality_is_refuted_although_it_is_right(tmp_path):
    """Stated limit: the same hardware under another name of the flop."""
    refuted_in_the_first_state(answer(tmp_path, renamed("b"), renamed("a")))


@needs_yosys
def test_the_same_flop_read_with_case_equality_is_proved(tmp_path):
    assert answer(tmp_path, renamed("b"), renamed("b")).status == "proved"
