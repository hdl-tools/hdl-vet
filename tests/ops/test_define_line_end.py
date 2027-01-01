"""A splice over the line break that ends a `define (found by the review of phase 9, item (e)).

The line break ends the body of a `define. A splice that puts a blank or a comment in place of that
line break joins the next line to the body. The raw tokens stay the same and the syntax tree does
not show the swallowed line, so the splice was judged blanks and comments only: it needed nothing.
Measured on `main`: `` `define W 4 `` followed by `` `unconnected_drive pull1 `` lost the pull of an
unconnected input, and a second `` `define Z `` in a header was swallowed, so the includer took the
`else branch of `` `ifdef Z ``. Both signed off "ok" with no comparison and no waiver.

RULES

DL1 A range that meets the line break that ends a `define line touches the define: it is never
    blanks and comments only. This holds for a range that starts at the line break, as well as
    for one that covers it, and for the line break after a line that a backslash continues.
DL2 A blank or a comment before the `define line, or after its line break, is still blanks and
    comments only.
"""

from __future__ import annotations

import pytest

from hdl_vet import equiv
from hdl_vet.ops import VetError
from override_design import Design

WHY = "the reviewer looked at it"
TOP = (
    "module top (input logic a, output logic y, output logic z);\n  sub u (.a(a), .y(z));\n  assign y = a;\nendmodule\n"
)
SUB = (
    "`define W 4\n`unconnected_drive pull1\n"
    "module sub (input wire a, input wire b, output wire y);\n  assign y = a & b;\nendmodule\n"
    "`nounconnected_drive\n"
)
CONTINUED = SUB.replace("`define W 4\n", "`define W \\\n  4\n")


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def design(tmp_path, sub: str = SUB) -> Design:
    return Design(tmp_path / "design", {"sub": sub, "top": TOP})


# --- DL1 -------------------------------------------------------------------------------------------


def at_break(vet, d: Design, after: bytes) -> int:
    """The offset of the line break that ends the line holding `after`."""
    data = vet.text(d.path("sub"))
    return data.index(b"\n", data.index(after))


@pytest.mark.parametrize("new", [b" ", b" /*\n*/", b" // a note"], ids=["blank", "block", "line"])
def test_a_splice_in_place_of_the_line_break_of_a_define_is_refused(tmp_path, new):
    d = design(tmp_path)
    vet = d.vet()
    at = at_break(vet, d, b"`define W")
    with pytest.raises(VetError):
        vet.splice(d.path("sub"), at, at + 1, new, old=b"\n")


def test_an_insertion_at_the_line_break_is_refused(tmp_path):
    d = design(tmp_path)
    vet = d.vet()
    at = at_break(vet, d, b"`define W")
    with pytest.raises(VetError):
        vet.splice(d.path("sub"), at, at, b" /*\n*/")


def test_the_line_break_after_a_continued_line_counts_too(tmp_path):
    d = design(tmp_path, CONTINUED)
    vet = d.vet()
    at = at_break(vet, d, b"  4")
    with pytest.raises(VetError):
        vet.splice(d.path("sub"), at, at + 1, b" ", old=b"\n")


def test_with_a_waiver_it_is_marked(tmp_path):
    d = design(tmp_path)
    vet = d.vet()
    at = at_break(vet, d, b"`define W")
    vet.splice(d.path("sub"), at, at + 1, b" ", old=b"\n", waiver=WHY)
    assert vet.session._marks, "the splice must be marked"


# --- DL2 -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("where", ["before", "after"])
def test_a_comment_beside_the_define_line_needs_nothing(tmp_path, where):
    d = design(tmp_path)
    vet = d.vet()
    at = 0 if where == "before" else at_break(vet, d, b"`define W") + 1
    vet.splice(d.path("sub"), at, at, b"// a note\n")
    result = vet.finish()
    assert result.ok, result.report()
    assert result.equivalence == [] and result.outside == [], result.report()
