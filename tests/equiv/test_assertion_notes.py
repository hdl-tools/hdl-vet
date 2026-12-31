"""Two gaps of the #50 item (assertions left out), found in its last review and stated in #265.

SA10 The note of SA2 is given also when the text of a `parameter` or a `localparam` of the module changes that
     only an assertion of the module uses: `localparam int D = 1;` edited to `2`, used only in `##D` of an
     assertion, changes what the assertion says. The same holds for a type parameter. A logic change beside such
     a parameter gives no note.
SA11 A file that starts with a UTF-8 byte order mark is blanked like any other: with a `sequence` in the design,
     a logic change beside it is "refuted", not "error".
"""

from __future__ import annotations

import pytest

from override_design import Design, records

pytestmark = pytest.mark.equiv

LEAF = (
    "module leaf (input logic clk, input logic d, output logic q);\n"
    "{body}"
    "  always_ff @(posedge clk) q <= d;\n"
    "endmodule\n"
)
TOP = "module top (input logic clk, input logic d, output logic q);\n  leaf u (.clk(clk), .d(d), .q(q));\nendmodule\n"
ONLY_ASSERTION = "  localparam int D = 1;\n  a0: assert property (@(posedge clk) d |-> ##D q);\n"
LOGIC_TOO = (
    "  localparam int D = 1;\n  logic [3:0] w;\n  assign w = 4'(D);\n"
    "  a0: assert property (@(posedge clk) d |-> ##D q);\n"
)
SEQUENCE = "  sequence s;\n    d ##1 d;\n  endsequence\n  c0: cover property (@(posedge clk) s);\n"


def notes(result) -> list[str]:
    return [n for n in result.notes if n.startswith("equivalence ")]


def test_a_parameter_only_an_assertion_uses_is_noted(tmp_path):
    """SA10."""
    d = Design(tmp_path / "d", {"leaf": LEAF.format(body=ONLY_ASSERTION), "top": TOP})
    v = d.vet()
    d.replace(v, "leaf", b"D = 1;", b"D = 2;")
    result = v.finish()
    assert records(result) == [("leaf", "proved")], result.report()
    (note,) = notes(result)
    assert note.startswith("equivalence leaf: "), note


def test_a_parameter_that_logic_uses_answers_by_the_logic(tmp_path):
    """SA10."""
    d = Design(tmp_path / "d", {"leaf": LEAF.format(body=LOGIC_TOO), "top": TOP})
    v = d.vet()
    d.replace(v, "leaf", b"q <= d;", b"q <= ~d;")
    result = v.finish()
    assert records(result) == [("leaf", "refuted")], result.report()
    assert notes(result) == []


@pytest.mark.parametrize("where", ["leaf", "top"])
def test_a_file_with_a_byte_order_mark_is_blanked(tmp_path, where):
    """SA11."""
    files = {"leaf": LEAF.format(body=SEQUENCE), "top": TOP}
    d = Design(tmp_path / "d", files)
    path = d.root / "rtl" / f"{where}.sv"
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    v = d.vet()
    d.replace(v, "leaf", b"q <= d;", b"q <= ~d;")
    result = v.finish()
    assert ("leaf", "refuted") in records(result), result.report()


TYPED = "  localparam type T = logic [1:0];\n  a0: assert property (@(posedge clk) d |-> ##($bits(T)) q);\n"


def test_a_type_parameter_only_an_assertion_uses_is_noted(tmp_path):
    """SA10."""
    d = Design(tmp_path / "d", {"leaf": LEAF.format(body=TYPED), "top": TOP})
    v = d.vet()
    d.replace(v, "leaf", b"logic [1:0];", b"logic [2:0];")
    result = v.finish()
    assert records(result) == [("leaf", "proved")], result.report()
    (note,) = notes(result)
    assert note.startswith("equivalence leaf: "), note
