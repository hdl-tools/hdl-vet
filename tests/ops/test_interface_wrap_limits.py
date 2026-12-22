"""What the wrapper of a module with interface ports cannot write (see `test_interface_wrap.py`).

WL1 A plain port of such a module that is an input of an enum type, an `inout` or not packed gives "error".
WL2 Such a module with a type parameter that an instance sets gives "error".
WL3 A plain module (no interface) with an output net that the parent drives too, and that the module reads, is
    judged without that driver: an edit can be a wrong "proved". A gap, pinned so that the manual stays true.
WL4 An unchanged child does not turn a modport member into x, in a module with interface ports or with an
    interface instance inside: a harmless edit is "proved" and a changed one "refuted". Both were "proved".
"""

from __future__ import annotations

import pytest

from override_design import Design, needs_yosys

BUS = "interface bus_if ();\n  logic a;\n  logic b;\n  modport slave (input a, output b);\nendinterface\n"
LEAF = "module m (input logic en, bus_if.slave p);\n  assign p.b = p.a & en;\nendmodule\n"
TOP = (
    "module top (input logic en, input logic a, output logic b);\n"
    "  bus_if i ();\n  assign i.a = a;\n  assign b = i.b;\n  m u0 (.en(en), .p(i.slave));\nendmodule\n"
)


def refused(tmp_path, files, word):
    design = Design(tmp_path / "d", files)
    vet = design.vet()
    design.replace(vet, "m", b"p.a & en", b"en & p.a")
    result = vet.finish()
    (record,) = [r for r in result.equivalence if r.module == "m"]
    assert record.status == "error", result.report()
    assert record.detail.startswith("m: ") and word in record.detail, record.detail


@needs_yosys
@pytest.mark.parametrize(
    ("port", "connection", "word"),
    [
        ("input pk::e_t x", ".x(pk::A)", "enum"),
        ("inout wire x", ".x()", "inout"),
        ("input logic x [2]", ".x('{en, en})", "not packed"),
    ],
    ids=["enum", "inout", "unpacked"],
)
def test_a_plain_port_that_the_wrapper_cannot_write_is_an_error(tmp_path, port, connection, word):
    """WL1."""
    files = {
        "pk": "package pk;\n  typedef enum logic {A, B} e_t;\nendpackage\n",
        "bus": BUS,
        "m": LEAF.replace("input logic en,", f"input logic en, {port},"),
        "top": TOP.replace("m u0 (.en(en),", f"m u0 (.en(en), {connection},"),
    }
    refused(tmp_path, files, word)


@needs_yosys
def test_a_type_parameter_that_is_set_is_an_error(tmp_path):
    """WL2."""
    leaf = LEAF.replace("module m (", "module m #(parameter type T = logic) (")
    root = TOP.replace("m u0 (", "m #(.T(logic [1:0])) u0 (")
    refused(tmp_path, {"bus": BUS, "m": leaf, "top": root}, "type parameter")


@needs_yosys
def test_an_output_net_that_the_parent_drives_too_can_be_proved_wrongly(tmp_path):
    """WL3: the real `c` is `v & y & en` before and `v & en` after."""
    files = {
        "m": "module m (input logic v, input logic en, output wire b, output logic c);\n"
        "  assign (strong0, weak1) b = v;\n  assign c = b & en;\nendmodule\n",
        "top": "module top (input logic v, input logic en, input logic y, output logic c, output wire bo);\n"
        "  assign (strong0, weak1) bo = y;\n  m u0 (.v(v), .en(en), .b(bo), .c(c));\nendmodule\n",
    }
    design = Design(tmp_path / "d", files)
    vet = design.vet()
    design.replace(vet, "m", b"assign c = b & en;", b"assign c = v & en;")
    result = vet.finish()
    assert [r.status for r in result.equivalence] == ["proved"], result.report()


@needs_yosys
@pytest.mark.parametrize(("new", "status"), [(b"en & p.a", "proved"), (b"en & ~p.a", "refuted")])
def test_an_unchanged_child_does_not_hide_a_member(tmp_path, new, status):
    """WL4: the child `c` reads `p.b` through the modport that can write it, and `s` is a plain child."""
    child = "module c (bus_if.slave p, output logic o);\n  assign o = p.b;\nendmodule\n"
    child += "module s (input logic i, output logic o);\n  assign o = i;\nendmodule\n"
    leaf = (
        "module m (input logic en, bus_if.slave p, output logic r, output logic q);\n  assign p.b = p.a & en;\n"
        "  c c0 (.p(p), .o(r));\n  s s0 (.i(en), .o(q));\nendmodule\n"
    )
    root = TOP.replace("m u0 (.en(en),", "m u0 (.en(en), .r(), .q(),")
    design = Design(tmp_path / "d", {"bus": BUS, "c": child, "m": leaf, "top": root})
    vet = design.vet()
    design.replace(vet, "m", b"p.a & en", new)
    result = vet.finish()
    assert [r.status for r in result.equivalence if r.module == "m"] == [status], result.report()


@needs_yosys
@pytest.mark.parametrize(("new", "status"), [(b"a & a", "proved"), (b"~a", "refuted")])
def test_an_unchanged_child_does_not_hide_a_member_of_an_instance(tmp_path, new, status):
    """WL4: `m` has no interface port; its child `c` has the modport that can write `i.b`."""
    bus = "interface bus_if ();\n  logic a;\n  logic b;\n  modport slave (input a, output b);\nendinterface\n"
    child = "module c (bus_if.slave p, output logic o);\n  assign o = p.b;\nendmodule\n"
    child += "module s (input logic i, output logic o);\n  assign o = i;\nendmodule\n"
    leaf = (
        "module m (input logic a, output logic r, output logic q);\n  bus_if i ();\n  assign i.a = a;\n"
        "  assign i.b = a;\n  c c0 (.p(i.slave), .o(r));\n  s s0 (.i(a), .o(q));\nendmodule\n"
    )
    root = "module top (input logic a, output logic r, output logic q);\n  m u0 (.a, .r, .q);\nendmodule\n"
    design = Design(tmp_path / "d", {"bus": bus, "c": child, "m": leaf, "top": root})
    vet = design.vet()
    design.replace(vet, "m", b"assign i.b = a;", b"assign i.b = " + new + b";")
    result = vet.finish()
    assert [r.status for r in result.equivalence if r.module == "m"] == [status], result.report()
