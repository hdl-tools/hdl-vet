"""The keyword `interface` where it opens no interface declaration (#251).

The check that a raw splice leaves the declarations of a file whole (`splice_stays`) counts opening and closing
keywords. Since #235 it reads the `interface` of a generic port as a name. The same keyword opens no declaration in
`virtual interface bus_if v;` and in `interface class C; endclass`, and every splice of such a file was refused.

IK1 A file in which `interface` stands in a `virtual interface` declaration or an `interface class` declaration is
    judged as if that keyword were a name: a splice that leaves the declarations whole is accepted.
IK2 This holds only when the file parses without an error, before and after the splice (as IF9 for generic ports).
IK3 A splice that changes the declarations is still refused: one that removes the `endinterface` of a real interface
    declaration, or (through the raw splice) one that turns a `virtual interface` declaration into an interface
    declaration.
IK4 End to end, an edit of an assignment in a module with a `virtual interface` member is taken, and the proof runs.
"""

from __future__ import annotations

import pytest

from hdl_vet.ops.common import VetError
from hdl_vet.slang_adapter.text import splice_stays
from override_design import Design

IFACE = "interface bus_if;\n  logic a;\nendinterface\n"


def stays(before: bytes, old: bytes, new: bytes) -> bool:
    """`splice_stays` for one splice inside the module `m`."""
    at = before.index(old)
    after = before[:at] + new + before[at + len(old) :]
    start = before.index(b"module m")
    end = before.index(b"endmodule\n", start) + len(b"endmodule\n")
    return splice_stays(before, after, [(start, end, start, end + len(new) - len(old))])


MODULES = {
    "virtual": (
        b"module m (input logic a, output logic y);\n  virtual interface bus_if v;\n  assign y = a;\nendmodule\n"
    ),
    "virtual_no_kw": b"module m (input logic a, output logic y);\n  virtual bus_if v;\n  assign y = a;\nendmodule\n",
    "class": (
        b"module m (input logic a, output logic y);\n  interface class C;\n  endclass\n  assign y = a;\nendmodule\n"
    ),
}


@pytest.mark.parametrize("name", sorted(MODULES))
def test_an_interface_keyword_that_opens_nothing_lets_a_splice_through(name):
    """IK1."""
    before = IFACE.encode() + MODULES[name]
    assert stays(before, b"assign y = a;", b"assign y = ~a;")


def test_a_parse_error_keeps_the_keyword(tmp_path):
    """IK2: the splice adds a parse error."""
    before = IFACE.encode() + MODULES["virtual"]
    assert not stays(before, b"assign y = a;", b"assign y = (a;")


def test_removing_an_endinterface_is_refused():
    """IK3."""
    before = IFACE.encode() + MODULES["virtual"].replace(b"endmodule", b"interface q;\n  endinterface\nendmodule")
    assert not stays(before, b"  endinterface\nendmodule", b"\nendmodule")


def test_turning_a_virtual_interface_into_a_declaration_is_refused(tmp_path):
    """IK3: through the raw splice, which judges the splice text before `splice_stays`."""
    top = "module top (input logic a, output logic y);\n  virtual interface bus_if v;\n  assign y = a;\nendmodule\n"
    d = Design(tmp_path / "d", {"bus_if": IFACE, "top": top})
    v = d.vet()
    with pytest.raises(VetError, match=r"^splice "):
        d.replace(v, "top", b"  virtual interface bus_if v;\n", b"  interface bus_if2;\n  endinterface\n")


def test_an_edit_in_a_module_with_a_virtual_interface_is_taken(tmp_path):
    """IK4."""
    top = "module top (input logic a, output logic y);\n  virtual interface bus_if v;\n  assign y = a;\nendmodule\n"
    d = Design(tmp_path / "d", {"bus_if": IFACE, "top": top})
    v = d.vet()
    d.replace(v, "top", b"assign y = a;", b"assign y = a & a;")
    result = v.finish()
    assert result.ok, result.report()
