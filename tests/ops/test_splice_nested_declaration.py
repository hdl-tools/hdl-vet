"""A raw splice that turns text beside it into a declaration (#257).

A raw splice inside one module may not hold a keyword that opens or closes a module, an interface, a
program, a package, a primitive, a config or a checker (`unconfined_reason`). But a splice can change
how the text beside it reads: removing `//` makes the rest of the line code. Found in the narrow review
of #251: uncommenting `// interface q; endinterface` inside a module was taken as an edit inside the
module, and uncommenting `// module sub (...); ... endmodule` inside a parent of `sub` was taken too.

ND1 A raw splice inside one module is outside the modules (refused with no waiver, and in
    `Result.outside` with one) when the keywords that open or close such a declaration, read in the
    module's text, are not the same sequence before and after the splice.
ND3 `bind` counts as such a keyword: uncommenting a `bind` inside a module puts an instance into another module.
ND2 The same words that stay in a comment or a string after the splice change nothing: the splice is
    inside.
"""

from __future__ import annotations

import pytest

from hdl_vet.ops.common import VetError
from override_design import Design

WHY = "reviewed by hand"


def top(line: str) -> str:
    return f"module top (input logic a, output logic y);\n{line}\n  assign y = a;\nendmodule\n"


UNCOMMENT = {
    "interface": "  // interface q; endinterface",
    "module": "  // module q (input logic a); endmodule",
    "package": "  // package q; endpackage",
    "bind": "  // bind top q_check c (.a(a));",
}


@pytest.mark.parametrize("kind", sorted(UNCOMMENT))
def test_uncommenting_a_declaration_is_outside(tmp_path, kind):
    """ND1."""
    line = UNCOMMENT[kind]
    d = Design(tmp_path / "d", {"top": top(line)})
    v = d.vet()
    with pytest.raises(VetError) as caught:
        d.replace(v, "top", b"  // ", b"  ")
    message = str(caught.value)
    assert message.startswith("splice top.sv: "), message
    assert "is outside the text of one module" in message, message


def test_uncommenting_with_a_waiver_is_outside(tmp_path):
    """ND1: with a waiver the splice is in `Result.outside`, not compared."""
    d = Design(tmp_path / "d", {"top": top(UNCOMMENT["interface"])})
    v = d.vet()
    d.replace(v, "top", b"  // ", b"  ", waiver=WHY)
    result = v.finish()
    assert result.equivalence == []
    assert [(o.file, o.waiver) for o in result.outside] == [("rtl/top.sv", WHY)]


def test_a_child_shadowed_by_an_uncommented_module_is_outside(tmp_path):
    """ND1: the case of the review, with a child `sub`."""
    sub = "module sub (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
    parent = (
        "module top (input logic a, output logic y);\n"
        "  // module sub (input logic a, output logic y); assign y = ~a; endmodule\n"
        "  sub u (.a(a), .y(y));\nendmodule\n"
    )
    d = Design(tmp_path / "d", {"sub": sub, "top": parent})
    v = d.vet()
    with pytest.raises(VetError, match=r"^splice top\.sv: .*is outside the text of one module"):
        d.replace(v, "top", b"  // m", b"  m")


@pytest.mark.parametrize(
    "line,old,new",
    [
        ("  // interface q; endinterface", b"// interface q", b"// interface r"),
        ("  // a note: interface q; endinterface", b"// a note", b"// another note"),
        ('  initial $display("interface q; endinterface");', b" q;", b" r;"),
    ],
)
def test_words_that_stay_in_a_comment_are_inside(tmp_path, line, old, new):
    """ND2."""
    d = Design(tmp_path / "d", {"top": top(line)})
    v = d.vet()
    d.replace(v, "top", old, new, waiver=WHY)
    result = v.finish()
    assert result.outside == []
