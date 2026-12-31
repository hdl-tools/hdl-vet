"""Assertions are left out of the comparison (#50).

The engine reads the design with Yosys's slang front end, which refuses concurrent assertions (`assert
property`, `assume property`, `cover property`, `property` and `sequence` declarations). A module that held
one answered "error", and the edit needed a waiver. The owner decided on 2026-12-31: leave such constructs
out of both sides, and note a difference in them. Covergroups, `specify` blocks and immediate assertions
already compare.

SA1 The concurrent assertions of the compared modules are left out of both sides. The record then answers as
    the logic says: "proved" for an edit that keeps the logic, "refuted" for one that changes it.
SA2 When the assertions of a compared module differ between the two sides, `Result.notes` holds a note that
    starts with `equivalence <module>: ` and says that its assertions changed and were not compared. The
    record still answers as the logic says.
SA3 An assertion whose action (the pass statement or the `else` statement) does anything but call system
    tasks (`$error`, `$display`, ...) writes logic: then nothing is left out, and the answer is as before
    ("error"), never "proved".
SA4 Assertions that are the same on both sides give no note.
"""

from __future__ import annotations

import pytest

from override_design import Design, records

pytestmark = pytest.mark.equiv

LEAF = (
    "module leaf #(parameter int W = 1) (input logic clk, input logic d, output logic q);\n"
    "  always_ff @(posedge clk) q <= d;\n"
    "{extra}"
    "endmodule\n"
)
TOP = (
    "module top (input logic clk, input logic d, output logic q);\n"
    "  leaf #(.W(1)) u (.clk(clk), .d(d), .q(q));\n"
    "endmodule\n"
)
KINDS = {
    "assert": "  a1: assert property (@(posedge clk) d |=> q);\n",
    "assume": "  property p;\n    @(posedge clk) d |=> q;\n  endproperty\n  assume property (p);\n",
    "cover": "  c1: cover property (@(posedge clk) d);\n",
    "sequence": (
        '  sequence s;\n    d ##1 q;\n  endsequence\n  a2: assert property (@(posedge clk) s |-> q) else $error("x");\n'
    ),
}


def design(tmp_path, extra: str) -> tuple[Design, object]:
    d = Design(tmp_path / "d", {"leaf": LEAF.format(extra=extra), "top": TOP})
    return d, d.vet()


def notes(result) -> list[str]:
    return [n for n in result.notes if n.startswith("equivalence ")]


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_an_edit_that_keeps_the_logic_is_proved(tmp_path, kind):
    """SA1, SA4."""
    _, v = design(tmp_path, KINDS[kind])
    v.module("top").instance("u").set_param("W", 2, was="1")
    result = v.finish()
    assert records(result) == [("top", "proved")], result.report()
    assert notes(result) == []


def test_a_logic_change_next_to_an_assertion_is_refuted(tmp_path):
    """SA1."""
    d, v = design(tmp_path, KINDS["assert"])
    d.replace(v, "leaf", b"q <= d;", b"q <= ~d;")
    result = v.finish()
    assert ("leaf", "refuted") in records(result), result.report()


def test_a_changed_assertion_is_noted(tmp_path):
    """SA2."""
    d, v = design(tmp_path, KINDS["assert"])
    d.replace(v, "leaf", b"d |=> q);", b"d |=> !q);")
    result = v.finish()
    assert records(result) == [("leaf", "proved")], result.report()
    (note,) = notes(result)
    assert note.startswith("equivalence leaf: "), note
    assert "assertion" in note, note


ACTION = "  logic hit;\n  initial hit = 0;\n  a1: assert property (@(posedge clk) d |=> q) else hit = 1;\n"


def test_an_assertion_that_writes_logic_is_not_left_out(tmp_path):
    """SA3: the worst result would be "proved"."""
    _, v = design(tmp_path, ACTION)
    v.module("top").instance("u").set_param("W", 2, was="1")
    result = v.finish()
    assert records(result) == [("top", "error")], result.report()
