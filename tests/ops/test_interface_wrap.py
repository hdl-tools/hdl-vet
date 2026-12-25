"""A module with interface ports, compared through a wrapper (phase 7a, #45).

Yosys cannot take a top module with an interface port, so such a module was always "error" ("top-level module 'm'
has unconnected interface port 'p'"). The owner chose on 2026-12-22 to compare it through a generated wrapper. A probe
on 2026-12-22 showed that the wrapper gives "proved" for a harmless edit and "refuted" for a changed one.

IF1 A module whose interface ports each have a modport is compared through a wrapper. The wrapper instantiates each
    interface and the module, and has a plain port `<port>__<member>` for each member of the modport, in the direction
    of the modport. The other ports of the module are ports of the wrapper with their own name. Both sides get the
    same wrapper. A harmless edit is "proved", a changed one "refuted". The record names the module, not the
    wrapper, and its detail writes a member as `p.b`, never as `p__b` or with the name of the wrapper. hdl-vet writes
    the wrapper only into the temporary copies.
IF2 The interface is instantiated with the parameter values of the interface instance that the port is connected to.
    These values are part of the set of the module: the record lists them as `<port>.<parameter>`. Two instances of
    the module connected to interfaces with other values are two sets, each with its own record, and an answer is
    never used again for another set.
IF3 The modport is the one of the port declaration or, when the declaration has none, the one of the connection.
    A port with neither, a generic `interface` port, and an array of interfaces give "error".
IF4 A modport is taken only when each of its members is a plain `input` or `output` of a variable or net of the
    interface with a packed type. A modport with an `inout` or `ref` member, a task or function, a clocking block or a
    modport expression gives "error". So does an interface that has logic of its own (a continuous assignment, a
    procedural block, an instance) or a port of its own: the wrapper drives each input member, and the interface
    must not drive it too.
IF5 A name `<port>__<member>` that is also the name of another port of the module gives "error".
IF6 The interface must be the same on both sides: an edit that changes the interface, or the modport, gives "error"
    for the module.
IF7 Each refusal of IF3 to IF6 is an "error" whose detail starts with the module and names the port.
IF8 An edit of a module with a generic `interface` port is taken, and the proof gives the "error" of IF3: its detail
    starts with the module and says that the port is a generic interface port. Before #235 the check of the splice
    refused the edit with a message about the file instead. The owner chose on 2026-12-25 to keep the refusal and
    make it clear.
IF9 The check that a splice leaves the declarations of the file whole reads `interface` as a port keyword only when
    the file parses without an error, before and after the splice. Found in the review of IF8: a splice that added a
    parse error made error recovery read a real `interface q;` declaration as a port.
"""

from __future__ import annotations

import pytest

from interface_wrap import BUS, LEAF, OLD, SAME, judge, one, top
from override_design import needs_yosys


@needs_yosys
def test_a_harmless_edit_is_proved(tmp_path):
    """IF1."""
    record, result = one(tmp_path, {"bus": BUS, "m": LEAF, "top": top(8)}, ("m", OLD, SAME))
    assert record.status == "proved", result.report()
    assert "hdl_vet" not in result.report()


@needs_yosys
def test_a_changed_edit_is_refuted_and_named_by_the_member(tmp_path):
    """IF1."""
    record, result = one(tmp_path, {"bus": BUS, "m": LEAF, "top": top(8)}, ("m", OLD, b"assign p.b = p.a;"))
    assert record.status == "refuted", result.report()
    assert "p.b" in record.detail
    assert "p__b" not in result.report() and "hdl_vet" not in result.report()


@needs_yosys
def test_the_other_ports_keep_their_name(tmp_path):
    """IF1: the enable is a plain port of the wrapper."""
    record, result = one(tmp_path, {"bus": BUS, "m": LEAF, "top": top(8)}, ("m", OLD, b"assign p.b = en ? p.a : '0;"))
    assert record.status == "refuted", result.report()


@needs_yosys
def test_the_interface_values_are_part_of_the_set(tmp_path):
    """IF2: the change differs only where W is 4."""
    edit = ("m", OLD, b"assign p.b = p.v ? p.a + ($bits(p.b) == 4) : '0;")
    got, result = judge(tmp_path, {"bus": BUS, "m": LEAF, "top": top(8, 4)}, edit)
    assert sorted((dict(r.params)["p.W"], r.status) for r in got) == [("4", "refuted"), ("8", "proved")], (
        result.report()
    )


@needs_yosys
def test_the_modport_of_the_connection_is_taken(tmp_path):
    """IF3."""
    leaf = LEAF.replace("bus_if.slave p", "bus_if p")
    record, result = one(tmp_path, {"bus": BUS, "m": leaf, "top": top(8)}, ("m", OLD, SAME))
    assert record.status == "proved", result.report()


def refused(tmp_path, files, *words, edits=None):
    record, result = one(tmp_path, files, *(edits or [("m", OLD, SAME)]))
    assert record.status == "error", result.report()
    assert record.detail.startswith("m: "), record.detail  # IF7
    for word in words:
        assert word in record.detail, record.detail
    return record


@needs_yosys
def test_a_port_with_no_modport_is_an_error(tmp_path):
    """IF3."""
    leaf = LEAF.replace("bus_if.slave p", "bus_if p")
    refused(tmp_path, {"bus": BUS, "m": leaf, "top": top(8, port="i{n}")}, "p", "modport")


@needs_yosys
def test_a_generic_interface_port_is_never_proved(tmp_path):
    """IF3, IF8."""
    leaf = LEAF.replace("bus_if.slave p", "interface p")
    record, result = one(tmp_path, {"bus": BUS, "m": leaf, "top": top(8)}, ("m", OLD, SAME))
    assert record.status == "error", result.report()
    assert record.detail.startswith("m: ") and "p" in record.detail, record.detail
    assert "generic interface port" in record.detail, record.detail


@needs_yosys
def test_an_array_of_interfaces_is_an_error(tmp_path):
    """IF3."""
    leaf = "module m (input logic en, bus_if.slave p [1]);\n  assign p[0].b = p[0].v ? p[0].a : '0;\nendmodule\n"
    root = (
        "module top (input logic en, input logic [7:0] a0, output logic [7:0] b0);\n"
        "  bus_if #(.W(8)) i0 [1] ();\n  assign i0[0].a = a0;\n  assign i0[0].v = en;\n  assign b0 = i0[0].b;\n"
        "  m u0 (.en(en), .p(i0));\nendmodule\n"
    )
    record, _ = one(
        tmp_path,
        {"bus": BUS, "m": leaf, "top": root},
        ("m", b"assign p[0].b = p[0].v", b"assign p[0].b = (p[0].v && 1'b1)"),
    )
    assert record.status == "error" and record.detail.startswith("m: ") and "array" in record.detail, record.detail


@needs_yosys
@pytest.mark.parametrize(
    ("modport", "word"),
    [
        ("modport slave (input a, inout v, output b);", "inout"),
        ("modport slave (input a, input v, output b, import f);", "function"),
        ("modport slave (input a, input v, output b, input .x(a[0]));", "expression"),
    ],
    ids=["inout", "import", "expression"],
)
def test_a_modport_that_is_not_plain_is_an_error(tmp_path, modport, word):
    """IF4."""
    bus = BUS.replace("modport slave (input a, input v, output b);", modport).replace(
        "endinterface", "  function automatic logic f(); return 1'b1; endfunction\nendinterface"
    )
    if word == "inout":  # an inout member must be a net
        bus = bus.replace("  logic v;\n", "  wire v;\n")
    refused(tmp_path, {"bus": bus, "m": LEAF, "top": top(8)}, "p", word)


@needs_yosys
def test_an_interface_with_logic_of_its_own_is_an_error(tmp_path):
    """IF4."""
    bus = BUS.replace("  logic v;\n", "  logic v;\n  logic w;\n  assign w = v;\n")
    refused(tmp_path, {"bus": bus, "m": LEAF, "top": top(8)}, "p", "logic of its own")


@needs_yosys
def test_a_member_port_name_that_clashes_is_an_error(tmp_path):
    """IF5."""
    leaf = LEAF.replace("input logic en,", "input logic en, input logic p__v,")
    root = top(8).replace("m u0 (.en(en),", "m u0 (.en(en), .p__v(en),")
    refused(tmp_path, {"bus": BUS, "m": leaf, "top": root}, "p__v")


@needs_yosys
def test_an_edit_of_the_interface_is_an_error(tmp_path):
    """IF6."""
    refused(
        tmp_path,
        {"bus": BUS, "m": LEAF, "top": top(8)},
        "p",
        edits=[("m", OLD, SAME), ("bus", b"  logic v;\n", b"  logic [1:0] v;\n")],
    )


def test_a_parse_error_does_not_make_an_interface_a_port():
    """IF9: the splice turns `(input a);` into `(input a, `."""
    from hdl_vet.slang_adapter.text import splice_stays

    before = b"module m (input a);\n interface q; virtual interface bus_if v; endinterface\n assign x = 1;\nendmodule\n"
    after = before.replace(b"(input a);", b"(input a, ")
    assert not splice_stays(before, after, [(0, len(before), 0, len(after))])
