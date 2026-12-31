"""Findings of the review of the #50 item (assertions left out), as rules.

SA5 Nothing is left out when an assertion, property, sequence or covergroup of the design writes or calls
    anything that #263 counts (AA7 to AA10), in its condition or in any expression it holds, a sequence match
    item included. Leaving the assertion out drops that write. Found in the review:
    `assert (c++ != 4'hf)` next to a concurrent assertion, and a change of logic that reads `c` was "proved".
SA6 Nothing is left out when the design declares an assertion, a property or a sequence outside every module (a
    package, an interface, the file level): a change to it would give no note.
SA7 The note of SA2 is given also when the text changes of something an assertion uses by name: a `let`, a
    function, a `default disable iff` or a `default clocking` of the module. Found in the review of the rebuilt
    item: `let L(x) = x;` edited to `!x`, used only by an assertion, gave "proved" with no note.
SA8 The note of SA2 compares every reading of the design, with and without SYNTHESIS: an assertion that changes
    only in the reading without SYNTHESIS is noted. Found in the same review.
SA9 A logic change that touches no assertion gives no note, also in a module with a `let` or a function that an
    assertion uses.
"""

from __future__ import annotations

import pytest

from override_design import Design, records

pytestmark = pytest.mark.equiv

TOP = (
    "module top (input logic clk, input logic rst, input logic d, output logic q);\n"
    "  leaf u (.clk(clk), .rst(rst), .d(d), .q(q));\n"
    "endmodule\n"
)
CONCURRENT = "  a0: assert property (@(posedge clk) d |=> q);\n"


def leaf(body: str, init: str = "") -> str:
    return (
        "module leaf (input logic clk, input logic rst, input logic d, output logic q);\n"
        f"  logic [3:0] c{init};\n"
        f"{body}"
        "endmodule\n"
    )


@pytest.mark.parametrize(
    "condition",
    ["assert (c++ != 4'hf);", "assert ((c += 1) != 4'hf);", "assert #0 ((c += 1) != 4'hf);"],
)
def test_a_write_in_a_condition_is_not_dropped(tmp_path, condition):
    """SA5: the worst result would be "proved"."""
    body = f"  always_ff @(posedge clk) begin q <= d; {condition} end\n" + CONCURRENT
    d = Design(tmp_path / "d", {"leaf": leaf(body, init=" = 0"), "top": TOP})
    v = d.vet()
    d.replace(v, "leaf", b"q <= d;", b"q <= d ^ c[0];")
    result = v.finish()
    assert records(result) != [("leaf", "proved")], result.report()
    assert not result.ok


PKG = "package p;\n  property stays(logic a);\n    a;\n  endproperty\nendpackage\n"


def test_a_property_outside_a_module_keeps_everything(tmp_path):
    """SA6: as before #50, the concurrent assertion stops the comparison."""
    body = "  always_ff @(posedge clk) q <= d;\n  a1: assert property (@(posedge clk) p::stays(d));\n"
    d = Design(tmp_path / "d", {"p": PKG, "leaf": leaf(body), "top": TOP})
    v = d.vet()
    d.replace(v, "leaf", b"q <= d;", b"q <= d ^ c[0];")
    result = v.finish()
    assert records(result) == [("leaf", "error")], result.report()


FF = "  always_ff @(posedge clk) q <= d;\n"
SA_LEAF = "module leaf #(parameter int W = 1) (input logic clk, input logic d, output logic q);\n{body}endmodule\n"
SA_TOP = (
    "module top (input logic clk, input logic d, output logic q);\n"
    "  leaf #(.W(1)) u (.clk(clk), .d(d), .q(q));\n"
    "endmodule\n"
)
USES = {
    "let": ("  let L(x) = x;\n" + FF + "  a0: assert property (@(posedge clk) L(d) |=> q);\n", b"= x;", b"= !x;"),
    "function": (
        "  function automatic logic f(logic a);\n    return a;\n  endfunction\n"
        + FF
        + "  a0: assert property (@(posedge clk) f(d) |=> q);\n",
        b"return a;",
        b"return !a;",
    ),
    "disable": (
        "  default disable iff (d);\n" + FF + "  a0: assert property (@(posedge clk) d |=> q);\n",
        b"iff (d)",
        b"iff (!d)",
    ),
    "plain_reading": (
        FF + "`ifdef SYNTHESIS\n  a0: assert property (@(posedge clk) d |=> q);\n`else\n"
        "  a0: assert property (@(posedge clk) d |=> !q);\n`endif\n",
        b"d |=> !q",
        b"d |=> q",
    ),
}


def sa_notes(result) -> list[str]:
    return [n for n in result.notes if n.startswith("equivalence ")]


@pytest.mark.parametrize("use", sorted(USES))
def test_a_change_of_what_an_assertion_uses_is_noted(tmp_path, use):
    """SA7, SA8."""
    body, old, new = USES[use]
    d = Design(tmp_path / "d", {"leaf": SA_LEAF.format(body=body), "top": SA_TOP})
    v = d.vet()
    d.replace(v, "leaf", old, new)
    result = v.finish()
    assert records(result) == [("leaf", "proved")], result.report()
    (note,) = sa_notes(result)
    assert note.startswith("equivalence leaf: "), note


@pytest.mark.parametrize("use", ["let", "function"])
def test_a_logic_change_beside_what_an_assertion_uses_has_no_note(tmp_path, use):
    """SA9."""
    body = USES[use][0]
    d = Design(tmp_path / "d", {"leaf": SA_LEAF.format(body=body), "top": SA_TOP})
    v = d.vet()
    d.replace(v, "leaf", b"q <= d;", b"q <= ~d;")
    result = v.finish()
    assert records(result) == [("leaf", "refuted")], result.report()
    assert sa_notes(result) == []
