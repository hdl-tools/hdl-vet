"""The first step: a register that is split over several cells (#168).

Rule I18 took one state cell as one flop, named by the nets that are exactly its output. Yosys
often writes one register as several cells: an array whose words are written under different
conditions, a struct whose fields are. Then no net is exactly one cell, the cells have no name,
and by rule I17 the whole pair fell back to the first step with every flop undefined, where a
gate that adds a flop of its own to an output of such a register is "proved" although it differs.

Measured on 2026-11-29 on the modules of one corpus design: of 20 modules with flops, 5 fell
back, all for this reason (`mem_q` of a FIFO in cells of 32 bits, registers of structs).

Owner decision of 2026-11-29: a group of cells that together are exactly one net is one flop.

RULES

I21  A flop is a public net whose bits are exactly the outputs of one or more state cells: every
     bit of the net is an output bit of one of the cells, and every output bit of each of the
     cells is a bit of the net. One cell with its net is the case of rule I18. The names of the
     same bits are one flop, as before.
I22  Such a flop is shared when the other side has a flop of the same name and width and every
     bit has the same kind on both sides, by rule I16 (no asynchronous pin, or an asynchronous
     reset to a constant from inputs alone). The two sides need not cut the register into the
     same cells. It is told to the solver as one net: each bit once.
I23  A flop of several cells that is not shared starts undefined when every one of its cells has
     no asynchronous pin, and otherwise follows rules I17 and I20 as one cell does.
I24  When a cell belongs to more than one such net (a net of the whole register and a net of one
     of its cells), the largest net is the flop, and the smaller nets inside it name nothing.
     Two such nets that share some cells and are not one inside the other are other state: the
     fallback of I17.
I25  A cell that is in no such net (some of its output bits have no public net, or the net that
     holds them has bits that are no state) is other state, as before: the fallback.

STATED LIMITS

- I24: a net that is one word of a register that the other side knows only as words, and not as
  the whole register, is not matched: the pair is not shared for that register, and its cells
  start undefined on both sides, or the pair falls back.
"""

from __future__ import annotations

import pytest

from equiv_designs import run
from hdl_vet import equiv

pytestmark = [pytest.mark.equiv]

needs_yosys = pytest.mark.skipif(not equiv.available(), reason="Yosys (hdl-vet[equiv]) is not installed")

PORTS = "input logic clk, input logic l, input logic d, input logic e, output logic q, output logic o"
OWN = "  logic a;\n  always_ff @(posedge clk) a <= a;\n"
TAIL = "  assign o = d;\n"

# One register, written so that Yosys makes more than one cell of it.
WORDS = (
    "  logic [1:0][3:0] r;\n"
    "  always_ff @(posedge clk) begin\n    r[0] <= {d, e, d, e};\n    if (e) r[1] <= r[0];\n  end\n"
)
FIELDS = (
    "  typedef struct packed { logic [2:0] head; logic flag; } pair_t;\n  pair_t r;\n"
    "  always_ff @(posedge clk) begin\n    r.head <= {d, e, d};\n    if (e) r.flag <= d;\n  end\n"
)
RESETS = (
    "  logic [1:0][3:0] r;\n"
    "  always_ff @(posedge clk or posedge l) if (l) r[0] <= 4'h0; else r[0] <= {d, e, d, e};\n"
    "  always_ff @(posedge clk) if (e) r[1] <= r[0];\n"
)
SHAPES = {"words": WORDS, "fields": FIELDS, "a-reset-on-one-word": RESETS}


def module(body: str) -> str:
    return f"module m ({PORTS});\n{body}endmodule\n"


def answer(tmp_path, gold: str, gate: str):
    return run(tmp_path, (gold,), (gate,), "m")


def refuted_in_the_first_state(result) -> None:
    assert result.status == "refuted", result
    assert "first state" in result.detail, result


# --- I21, I22: a register of several cells is shared ------------------------------------------------


@needs_yosys
@pytest.mark.parametrize("shape", SHAPES)
def test_a_flop_of_the_gate_added_to_a_split_register_is_refuted(tmp_path, shape):
    gold = module(SHAPES[shape] + "  assign q = ^r;\n" + TAIL)
    gate = module(SHAPES[shape] + OWN + "  assign q = ^r ^ a;\n" + TAIL)
    refuted_in_the_first_state(answer(tmp_path, gold, gate))


@needs_yosys
@pytest.mark.parametrize("shape", SHAPES)
def test_the_same_split_register_is_proved(tmp_path, shape):
    text = module(SHAPES[shape] + "  assign q = ^r;\n" + TAIL)
    assert answer(tmp_path, text, text).status == "proved"


@needs_yosys
@pytest.mark.parametrize("shape", SHAPES)
def test_logic_behind_a_split_register_written_in_another_way_is_proved(tmp_path, shape):
    gold = module(SHAPES[shape] + "  assign q = ^r & d;\n" + TAIL)
    gate = module(SHAPES[shape] + "  assign q = ~(~(^r) | ~d);\n" + TAIL)
    assert answer(tmp_path, gold, gate).status == "proved"


ONE_CELL = "  logic [1:0][3:0] r;\n  always_ff @(posedge clk) r <= {r[0], d, e, d, e};\n"
TWO_CELLS = (
    "  logic [1:0][3:0] r;\n"
    "  always_ff @(posedge clk) r[0] <= {d, e, d, e};\n  always_ff @(posedge clk) r[1] <= r[0];\n"
)


@needs_yosys
def test_the_two_sides_need_not_cut_the_register_in_the_same_way(tmp_path):
    gold = module(ONE_CELL + "  assign q = ^r;\n" + TAIL)
    assert answer(tmp_path, gold, module(TWO_CELLS + "  assign q = ^r;\n" + TAIL)).status == "proved"
    gate = module(TWO_CELLS + OWN + "  assign q = ^r ^ a;\n" + TAIL)
    refuted_in_the_first_state(answer(tmp_path, gold, gate))


# --- I23: a split register on one side only ---------------------------------------------------------


@needs_yosys
def test_a_split_register_that_only_the_gate_has_is_refuted_against_a_constant(tmp_path):
    """The register only ever holds 0 after its first edges, so only the first state differs from the gold."""
    zeros = (
        "  logic [1:0][3:0] r;\n  always_ff @(posedge clk) begin\n    r[0] <= 4'h0;\n    if (e) r[1] <= 4'h0;\n  end\n"
    )
    gold = module("  assign q = 1'b0;\n" + TAIL)
    gate = module(zeros + "  assign q = r[1][3];\n" + TAIL)
    refuted_in_the_first_state(answer(tmp_path, gold, gate))


# --- I24, I25: what is no flop of its own -----------------------------------------------------------


@needs_yosys
def test_a_name_for_one_word_beside_the_name_of_the_register(tmp_path):
    words = WORDS + "  logic [3:0] low;\n  assign low = r[0];\n"
    gold = module(words + "  assign q = ^r ^ low[0];\n" + TAIL)
    assert answer(tmp_path, gold, gold).status == "proved"
    gate = module(words + OWN + "  assign q = ^r ^ low[0] ^ a;\n" + TAIL)
    refuted_in_the_first_state(answer(tmp_path, gold, gate))


LOADS = (
    "  logic [1:0][3:0] r;\n"
    "  always_ff @(posedge clk or posedge l) if (l) r[0] <= {4{d}}; else r[0] <= {d, e, d, e};\n"
    "  always_ff @(posedge clk) if (e) r[1] <= r[0];\n"
)


@needs_yosys
def test_a_split_register_with_a_load_of_a_net_falls_back(tmp_path):
    """The fallback and its stated limit: the same text is proved, a plain hole is refuted, and this one is not."""
    text = module(LOADS + "  assign q = ^r;\n" + TAIL)
    assert answer(tmp_path, text, text).status == "proved"
    hole = module(LOADS + OWN + "  assign q = ^r;\n  assign o = a;\n")
    refuted_in_the_first_state(answer(tmp_path, module(LOADS + "  assign q = ^r;\n  assign o = 1'b0;\n"), hole))
    limit = module(LOADS + OWN + "  assign q = ^r ^ a;\n" + TAIL)
    assert answer(tmp_path, text, limit).status == "proved"
