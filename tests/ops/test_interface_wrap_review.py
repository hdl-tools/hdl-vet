"""Findings of the review of the interface wrapper (phase 7a, 2026-12-23). It extends `test_interface_wrap.py`.

IR1 A modport member that is a net gives "error" for the module. The wrapper keeps only the drivers inside the
    module, so a driver of the net outside the module was lost, and an edit that read the member back was "proved"
    although the real value is the wired value of both drivers. The detail names the member and says that it is a
    net. (A plain output port of net type that the parent drives too has the same gap; it is a stated limit of its
    own, not changed here.)
IR2 Two interface ports of one instance of the module that are connected to the same interface instance give
    "error". The wrapper treats them as independent, so a loop that an edit closes through the shared interface is
    not seen. The detail names both ports.
IR3 A refutation names each member once (`p.b`, not `p.b, p.b`).
IR4 A name `<port>__<member>` that is declared anywhere in the module, not only as a port, gives "error" (IF5).
IR6 A member that is also written outside the instance of the module (by the parent, by a sibling through another
    modport, in a procedure) gives "error". The wrapper keeps only the writers inside the module, so the value of a
    variable that two procedures write was lost and an edit that read it was "proved" (second review, 2026-12-23).
    The detail names the member.
IR7 An output member that the module (with everything below it) never writes, and that is written outside it, is an
    input of the wrapper: it takes every value, which covers the value of the real writer. This is how
    `demo_ss_bus_top` of demo_ss-sv-interface leaves `cpu0_axi.buser` to its harness. A harmless edit is "proved", a
    changed one "refuted". An edit that makes the module write the member gives "error" (IF6).
IR5 Only the names that hdl-vet made are written back. A name of the design that starts like them
    (`hdl_vet_unit`) stays as it is in a detail.

Stated limits, each "error" and pinned here:
- An output member that nothing drives is undefined in the wrapper, so the sign-off gives "error" (ADR-0005 D1).
- A value parameter of enum type that an instance sets gives "error": the wrapper writes the value as a number.
"""

from __future__ import annotations

import pytest

from interface_wrap import BUS, LEAF, OLD, SAME, one, top
from override_design import needs_yosys

NET_BUS = (
    "interface bus_if ();\n  logic en;\n  logic v;\n  wire b;\n  logic c;\n"
    "  modport slave (input en, input v, output b, output c);\nendinterface\n"
)
NET_TOP = (
    "module top (input logic en, input logic v, input logic y, output logic c, output logic bo);\n"
    "  bus_if i ();\n  assign i.en = en;\n  assign i.v = v;\n  assign (strong0, weak1) i.b = y;\n"
    "  assign c = i.c;\n  assign bo = i.b;\n  m u0 (.p(i.slave));\nendmodule\n"
)
NET_LEAF = "module m (bus_if.slave p);\n  assign (strong0, weak1) p.b = p.v;\n  assign p.c = p.b & p.en;\nendmodule\n"


def error(record, result, *words):
    assert record.status == "error", result.report()
    assert record.detail.startswith("m: "), record.detail
    for word in words:
        assert word in record.detail, record.detail


@needs_yosys
def test_a_net_member_is_an_error(tmp_path):
    """IR1: the reviewer's wired AND: `c` is `v & y & en` before and `v & en` after."""
    record, result = one(
        tmp_path,
        {"bus": NET_BUS, "m": NET_LEAF, "top": NET_TOP},
        ("m", b"assign p.c = p.b & p.en;", b"assign p.c = p.v & p.en;"),
    )
    error(record, result, "p.b", "net")


@needs_yosys
def test_two_ports_on_one_interface_instance_are_an_error(tmp_path):
    """IR2."""
    leaf = (
        "module m (input logic en, bus_if.slave p, bus_if.master q);\n"
        "  assign p.b = p.v ? p.a : '0;\n  assign q.a = q.b;\n  assign q.v = en;\nendmodule\n"
    )
    root = (
        "module top (input logic en, output logic [7:0] b0);\n"
        "  bus_if #(.W(8)) i ();\n  assign b0 = i.b;\n  m u0 (.en(en), .p(i.slave), .q(i.master));\nendmodule\n"
    )
    record, result = one(tmp_path, {"bus": BUS, "m": leaf, "top": root}, ("m", OLD, SAME))
    error(record, result, "p", "q")


@needs_yosys
def test_a_refutation_names_each_member_once(tmp_path):
    """IR3."""
    record, result = one(tmp_path, {"bus": BUS, "m": LEAF, "top": top(8)}, ("m", OLD, b"assign p.b = p.a;"))
    assert record.status == "refuted", result.report()
    assert record.detail.count("p.b") == 1, record.detail


@needs_yosys
def test_a_declared_name_like_a_member_port_is_an_error(tmp_path):
    """IR4."""
    body = LEAF.split(");\n", 1)[1]
    leaf = "module m (input logic en, bus_if.slave p);\n  logic p__b;\n  assign p__b = p.v;\n" + body
    record, result = one(tmp_path, {"bus": BUS, "m": leaf, "top": top(8)}, ("m", OLD, SAME))
    error(record, result, "p__b")


@needs_yosys
def test_a_name_of_the_design_is_not_rewritten(tmp_path):
    """IR5."""
    leaf = (
        "module m (input logic en, bus_if.slave p);\n  logic hdl_vet_unit;\n"
        "  always_comb hdl_vet_unit = p.v;\n  assign p.b = hdl_vet_unit ? p.a : '0;\nendmodule\n"
    )
    record, result = one(
        tmp_path,
        {"bus": BUS, "m": leaf, "top": top(8)},
        ("m", b"always_comb hdl_vet_unit = p.v;", b"always_comb hdl_vet_unit = ~p.v;"),
    )
    assert record.status == "refuted", result.report()
    assert "module" not in record.detail.replace("module m", ""), record.detail


@needs_yosys
def test_an_output_member_that_the_module_does_not_drive_is_an_error(tmp_path):
    """Stated limit."""
    leaf = "module m (input logic en, bus_if.slave p, output logic r);\n  assign r = p.b[0] & en;\nendmodule\n"
    root = top(8).replace("m u0 (.en(en),", "m u0 (.en(en), .r(),")
    record, result = one(
        tmp_path, {"bus": BUS, "m": leaf, "top": root}, ("m", b"assign r = p.b[0] & en;", b"assign r = en & p.b[0];")
    )
    assert record.status == "error", result.report()


READER = "module m (input logic en, bus_if.slave p, output logic r);\n  assign r = p.b[0] & en;\nendmodule\n"
READ_TOP = (
    top(8)
    .replace("  assign i0.v = en;\n", "  assign i0.v = en;\n  assign i0.b = a0;\n")
    .replace("m u0 (.en(en),", "m u0 (.en(en), .r(),")
)


@needs_yosys
@pytest.mark.parametrize(
    ("new", "status"),
    [(b"assign r = en & p.b[0];", "proved"), (b"assign r = p.b[1] & en;", "refuted")],
    ids=["harmless", "changed"],
)
def test_an_output_member_written_only_outside_is_an_input(tmp_path, new, status):
    """IR7."""
    record, result = one(tmp_path, {"bus": BUS, "m": READER, "top": READ_TOP}, ("m", b"assign r = p.b[0] & en;", new))
    assert record.status == status, result.report()


@needs_yosys
def test_an_edit_that_starts_to_write_the_member_is_an_error(tmp_path):
    """IR7."""
    record, result = one(
        tmp_path,
        {"bus": BUS, "m": READER, "top": READ_TOP},
        ("m", b"assign r = p.b[0] & en;", b"assign r = p.b[0] & en;\n  assign p.b = '0;"),
    )
    error(record, result, "p.b")


@needs_yosys
def test_an_enum_parameter_set_by_the_instance_is_an_error(tmp_path):
    """Stated limit."""
    pkg = "package k;\n  typedef enum logic [1:0] {A, B, C} e_t;\nendpackage\n"
    leaf = LEAF.replace("module m (", "module m #(parameter k::e_t K = k::A) (").replace(
        "p.v ? p.a : '0", "(p.v && K == k::C) ? p.a : '0"
    )
    root = top(8).replace("m u0 (", "m #(.K(k::C)) u0 (")
    record, result = one(
        tmp_path,
        {"k": pkg, "bus": BUS, "m": leaf, "top": root},
        ("m", b"assign p.b = (p.v && K == k::C) ? p.a : '0;", b"assign p.b = (p.v && 1'b1 && K == k::C) ? p.a : '0;"),
    )
    assert record.status == "error", result.report()


VAR_BUS = (
    "interface bus_if ();\n  logic s;\n  logic v;\n  logic b;\n  logic c;\n"
    "  modport slave (input s, input v, output b, output c);\n"
    "  modport other (input s, input v, output b);\nendinterface\n"
)
VAR_LEAF = (
    "module m (input logic clk, bus_if.slave p);\n  logic r;\n"
    "  always @(posedge clk) if (!p.s) p.b <= p.v;\n  always @(posedge clk) if (!p.s) r <= p.v;\n"
    "  assign p.c = p.b;\nendmodule\n"
)
OUTSIDE = {
    "parent": ("  always @(posedge clk) if (s) i.b <= y;\n", ""),
    "sibling": (
        "  o u1 (.clk(clk), .y(y), .p(i.other));\n",
        "module o (input logic clk, input logic y, bus_if.other p);\n"
        "  always @(posedge clk) if (p.s) p.b <= y;\nendmodule\n",
    ),
}


@needs_yosys
@pytest.mark.parametrize("where", sorted(OUTSIDE))
def test_a_member_written_outside_the_module_is_an_error(tmp_path, where):
    """IR6: when `s` is 1 the real `b` takes `y`, and `r` keeps its value."""
    writer, extra = OUTSIDE[where]
    root = (
        "module top (input logic clk, input logic s, input logic v, input logic y, output logic c);\n"
        f"  bus_if i ();\n  assign i.s = s;\n  assign i.v = v;\n{writer}"
        "  assign c = i.c;\n  m u0 (.clk(clk), .p(i.slave));\nendmodule\n" + extra
    )
    record, result = one(
        tmp_path,
        {"bus": VAR_BUS, "m": VAR_LEAF, "top": root},
        ("m", b"assign p.c = p.b;", b"assign p.c = r;"),
    )
    error(record, result, "p.b")
