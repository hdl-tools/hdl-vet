"""A value may read a member of an interface (phase 7b, #45).

The owner chose on 2026-12-22 that a script may read an interface member, and that no operation writes one or adds or
connects an interface port. A probe on 2026-12-23 showed that `add_assign` already reads a member, while
`override_net`, `replace_expr` and the `connect` of `insert_cell_on_net` refuse it ("reads 'p', which hdl-vet cannot
follow").

A member path is `<head>.<member>`, with a select after it if you like (`p.a[3:0]`). The head is an interface port of
the module with a modport, or an interface instance in the module that is not in an array. The member is a variable or
a net of the interface in every elaborated body of the module.

IM1 `add_assign` takes an expression that reads a member path. A harmless call is "proved".
IM2 `override_net`, `replace_expr` and the `connect` of `insert_cell_on_net` take a value that reads a member path.
    The edit is written as for any other value, and the sign-off judges it as for any other value.
IM3 The loop check follows members. A member is a node of the walk like a net of the module: a driver inside the
    module of the member is followed, and a name that reads the member is driven by it. So a value is refused with
    "loop" when it reads a member that the net drives inside the module, also through other nets and members.
    A driver outside the module of a member of an interface port (the parent, a sibling through another modport) is
    followed by the walk over the modules above (#241), as for an input port. For a member of an interface instance
    of the module, see IM7.
IM4 A value is refused with "cannot follow" when its path names an element of an array of interfaces (`ia[0].a`,
    `p[0].a`), or reads a member of a generic interface port, or of an interface with logic of its own or ports of
    its own (a loop could go through the interface). The same holds for a path whose member is not a variable or a
    net (a modport, a nested interface) and a path of more than one member step. A port that is connected to an
    element of an array (`.p(ia[1].slave)`) is refused with "loop": the walk over the modules above (#241) counts
    the array as one name that every name drives. This over-refuses.
    A module that holds a child connected to the interface counts the child as reading every name (rules OC3
    and OC14 of #238), so there a value that reads the interface is refused with "loop". This over-refuses.
IM5 The enable of `override_net` stays a one-bit input port of the module, and a member is never the net of
    `override_net` or the target of `replace_expr`: each is refused, and the message starts with the operation and
    the module.
"""

from __future__ import annotations

import pytest

from hdl_vet.ops.common import VetError
from interface_wrap import BUS
from override_design import Design, needs_yosys

LEAF = (
    "module m (input logic en, input logic [7:0] x, bus_if.slave p, output logic [7:0] y);\n"
    "  logic [7:0] t;\n  assign t = x;\n  assign y = t;\n  assign p.b = p.v ? p.a : '0;\nendmodule\n"
)
TOP = (
    "module top (input logic en, input logic [7:0] a0, output logic [7:0] b0, output logic [7:0] y0);\n"
    "  bus_if #(.W(8)) i0 ();\n  logic [7:0] c, d;\n"
    "  assign c = a0;\n  assign i0.a = c;\n  assign i0.v = en;\n  assign d = i0.b;\n  assign b0 = d;\n"
    "  m u0 (.en(en), .x(a0), .p(i0.slave), .y(y0));\nendmodule\n"
)
CELL = (
    "module gate_c (input logic [7:0] d_i, input logic e_i, input logic [7:0] k_i, output logic [7:0] q_o);\n"
    "  assign q_o = e_i ? k_i : d_i;\nendmodule\n"
)


def design(tmp_path, *, bus=BUS, leaf=LEAF, top=TOP):
    d = Design(tmp_path / "d", {"bus": bus, "m": leaf, "top": top, "gate_c": CELL})
    return d, d.vet()


def status(vet, module):
    got = [r for r in vet.finish().equivalence if r.module == module]
    assert len(got) == 1, got
    return got[0]


def en(mod):
    """The enable must be a port added in this run; a port of the input design is refused."""
    mod.add_port("test_en", "input")
    return mod


def refused(vet, module, call, *words):
    with pytest.raises(VetError) as e:
        call(en(vet.module(module)))
    text = str(e.value)
    assert any(text.startswith(f"{op} {module}: ") for op in ("override_net", "replace_expr")), text
    for w in words:
        assert w in text, text
    return text


@needs_yosys
def test_add_assign_reads_a_port_member(tmp_path):
    """IM1."""
    _, vet = design(tmp_path)
    m = vet.module("m")
    m.add_wire("w", 8)
    m.add_assign("w", "p.a")
    assert status(vet, "m").status == "proved"


@needs_yosys
def test_add_assign_reads_an_instance_member(tmp_path):
    """IM1."""
    _, vet = design(tmp_path)
    top = vet.module("top")
    top.add_wire("w", 8)
    top.add_assign("w", "i0.b")
    assert status(vet, "top").status == "proved"


@needs_yosys
def test_override_net_reads_a_port_member(tmp_path):
    """IM2: through the wrapper of phase 7a."""
    d, vet = design(tmp_path)
    en(vet.module("m")).override_net("t", "p.a[7:0]", enable="test_en")
    assert "en ? p.a[7:0] : t_pre" in d.text(vet, "m")
    record = status(vet, "m")
    assert record.status == "proved", record.detail


@needs_yosys
def test_override_net_reads_an_instance_member(tmp_path):
    """IM2: a `top` without the child, because a child connected to `i0` reads every name (OC3, OC14)."""
    top = TOP.replace("  m u0 (.en(en), .x(a0), .p(i0.slave), .y(y0));\n", "  assign y0 = a0;\n  assign i0.b = a0;\n")
    d, vet = design(tmp_path, top=top)
    en(vet.module("top")).override_net("b0", "i0.a", enable="test_en")
    assert "en ? i0.a : b0_pre" in d.text(vet, "top")
    record = status(vet, "top")
    assert record.status == "proved", record.detail


def test_replace_expr_reads_a_member(tmp_path):
    """IM2."""
    d, vet = design(tmp_path)
    vet.module("m").replace_expr("t", "x ^ p.a", waiver="a test")
    assert "assign t = x ^ p.a;" in d.text(vet, "m")


def test_the_connect_of_a_cell_reads_a_member(tmp_path):
    """IM2."""
    d, vet = design(tmp_path)
    en(vet.module("m")).insert_cell_on_net(
        "t", "gate_c", name="u_c", data_in="d_i", data_out="q_o", enable_pin="e_i", enable="test_en",
        connect={"k_i": "p.a"}, waiver="a test",
    )  # fmt: skip
    assert ".k_i(p.a)" in d.text(vet, "m").replace(" ", "")


def test_a_member_that_the_net_drives_is_a_loop(tmp_path):
    """IM3: `t` drives `p.b`, and the value reads `p.b`."""
    leaf = LEAF.replace("assign p.b = p.v ? p.a : '0;", "assign p.b = t;")
    _, vet = design(tmp_path, leaf=leaf)
    refused(vet, "m", lambda m: m.override_net("t", "p.b", enable="test_en"), "loop", "p.b")


def test_a_net_that_reads_a_member_the_net_drives_is_a_loop(tmp_path):
    """IM3: `c` drives `i0.a`; the parent's `assign d = i0.a` makes `d` driven by `c`."""
    top = TOP.replace("assign d = i0.b;", "assign d = i0.a;")
    _, vet = design(tmp_path / "1", top=top)
    refused(vet, "top", lambda t: t.override_net("c", "d", enable="test_en"), "loop")
    _, vet = design(tmp_path / "2", top=top)
    refused(vet, "top", lambda t: t.override_net("c", "i0.a", enable="test_en"), "loop")


def test_a_replace_expr_loop_through_a_member_is_refused(tmp_path):
    """IM3: replace_expr has the same check."""
    leaf = LEAF.replace("assign p.b = p.v ? p.a : '0;", "assign p.b = t;")
    _, vet = design(tmp_path, leaf=leaf)
    refused(vet, "m", lambda m: m.replace_expr("t", "p.b", waiver="a test"), "loop")


def test_a_member_written_by_the_parent_is_not_followed(tmp_path):
    """IM3: `p.a` is driven by `top`, outside `m`: no loop inside `m`."""
    d, vet = design(tmp_path)
    en(vet.module("m")).override_net("y", "p.a", enable="test_en")
    assert "en ? p.a : y_pre" in d.text(vet, "m")


def test_a_member_of_an_interface_array_cannot_be_followed(tmp_path):
    """IM4."""
    top = TOP.replace("bus_if #(.W(8)) i0 ();", "bus_if #(.W(8)) i0 ();\n  bus_if #(.W(8)) ia [2] ();")
    _, vet = design(tmp_path, top=top)
    refused(vet, "top", lambda t: t.override_net("b0", "ia[0].a", enable="test_en"), "cannot follow")


def test_a_member_of_an_interface_with_logic_cannot_be_followed(tmp_path):
    """IM4: a loop could go through `assign e = a;` in the interface."""
    bus = BUS.replace("modport slave", "logic [W-1:0] e;\n  assign e = a;\n  modport slave")
    _, vet = design(tmp_path, bus=bus)
    refused(vet, "top", lambda t: t.override_net("c", "i0.e", enable="test_en"), "cannot follow")


def test_a_generic_interface_port_cannot_be_followed(tmp_path):
    """IM4."""
    leaf = LEAF.replace("bus_if.slave p", "interface p")
    _, vet = design(tmp_path, leaf=leaf)
    refused(vet, "m", lambda m: m.override_net("t", "p.a", enable="test_en"), "cannot follow")


@pytest.mark.parametrize("value", ["i0.slave", "i0.a.b"])
def test_a_path_that_is_not_a_member_variable_cannot_be_followed(tmp_path, value):
    """IM4."""
    _, vet = design(tmp_path)
    with pytest.raises(VetError) as e:
        en(vet.module("top")).override_net("b0", value, enable="test_en")
    assert str(e.value).startswith("override_net top: "), e.value


def test_a_member_is_not_an_enable(tmp_path):
    """IM5."""
    _, vet = design(tmp_path)
    refused(vet, "m", lambda m: m.override_net("t", "x", enable="p.v"))


@pytest.mark.parametrize("op", ["override_net", "replace_expr"])
def test_a_member_is_never_written(tmp_path, op):
    """IM5."""
    _, vet = design(tmp_path)
    if op == "override_net":
        refused(vet, "m", lambda m: m.override_net("p.b", "x", enable="test_en"))
    else:
        refused(vet, "m", lambda m: m.replace_expr("p.b", "x", waiver="a test"))


def test_a_port_on_an_element_of_an_array_is_refused(tmp_path):
    """IM4: an over-refusal. Nothing closes a loop here, but the walk above takes the array as one name."""
    top = (
        "module top (input logic en, input logic [7:0] a0, output logic [7:0] b0, output logic [7:0] y0);\n"
        "  bus_if #(.W(8)) ia [2] ();\n  assign ia[1].a = a0;\n  assign ia[1].v = en;\n  assign b0 = ia[1].b;\n"
        "  m u0 (.en(en), .x(a0), .p(ia[1].slave), .y(y0));\nendmodule\n"
    )
    _, vet = design(tmp_path, top=top)
    refused(vet, "m", lambda m: m.override_net("t", "p.a", enable="test_en"), "loop")
