"""A net with a second driver from a child that the proof keeps as a box (review of phase 7a, 2026-12-23).

A child that is the same on both sides (`same`) or inert is kept as a box. The engine turns each output pin of a
box into a free input of the module (`expose -evert`). When the parent drives the same net too, the net has two
drivers in the copy: the free pin and the parent's driver. Nothing refused this, and the free pin won. So an edit
that changed the parent's driver was "proved". Found on `main` with no interface at all.

TD1 A changed edit of a driver of a net that an output pin of a box drives too is never "proved".
TD2 This holds for a child that leaves its output undriven, one that drives it, an interface member that a child
    only reads (the child's port is an output of the box), and a net member that a child drives.
TD3 A harmless edit is never "refuted" for it.
TD5 Two tri-state drivers that fight after the edit are never "proved". Today the engine has no model for them and
    gives "error"; this test keeps it so if the engine learns them.
TD6 A warning of Yosys about drivers that the check cannot read gives "error": the answer never rests on a warning
    that was not understood.
TD4 A module whose nets each have one driver is compared as before: its unchanged children stay boxes, so a harmless
    edit of a large design is still "proved" in the time it took before.
"""

from __future__ import annotations

import pytest

from hdl_vet import equiv
from override_design import Design, needs_yosys

S = "module s (input logic i, output logic o);\n  assign o = i;\nendmodule\n"
HEAD = "module m (input logic en, input logic [7:0] a, output logic r, output logic q);\n"
TOP = (
    "module top (input logic en, input logic [7:0] a, output logic r, output logic q);\n"
    "  m u0 (.en, .a, .r, .q);\nendmodule\n"
)
BUS = (
    "interface bus_if ();\n  logic [7:0] a;\n  logic v;\n  logic [7:0] b;\n"
    "  modport slave (input a, input v, output b);\nendinterface\n"
)
NET_BUS = BUS.replace("logic [7:0] b;", "wire [7:0] b;")
READER = "module c (bus_if.slave p, output logic o);\n  assign o = p.b[0];\nendmodule\n"
WRITER = "module cw (bus_if.slave p);\n  assign p.b = p.a;\nendmodule\n"

CASES = {
    "undriven-child": (
        {
            "m": HEAD + "  wire [7:0] t;\n  assign t = a;\n  s s0 (.i(en), .o(q));\n  u u0 (.i(a), .o(t));\n"
            "  assign r = t[0];\nendmodule\n" + S + "module u (input logic [7:0] i, output wire [7:0] o);\nendmodule\n",
        },
        "assign t = a;",
    ),
    "driving-child": (
        {
            "m": HEAD + "  wire [7:0] t;\n  assign t = a;\n  s s0 (.i(en), .o(q));\n  u u0 (.i(a), .o(t));\n"
            "  assign r = t[0];\nendmodule\n"
            + S
            + "module u (input logic [7:0] i, output wire [7:0] o);\n  assign o = i;\nendmodule\n",
        },
        "assign t = a;",
    ),
    "interface-reader": (
        {
            "bus": BUS,
            "m": HEAD + "  bus_if i ();\n  assign i.a = a;\n  assign i.v = en;\n  assign i.b = a;\n"
            "  s s0 (.i(en), .o(q));\n  c c0 (.p(i.slave), .o(r));\nendmodule\n" + S + READER,
        },
        "assign i.b = a;",
    ),
    "net-member": (
        {
            "bus": NET_BUS,
            "m": HEAD + "  bus_if i ();\n  assign i.a = a;\n  assign i.v = en;\n  assign i.b = a;\n"
            "  s s0 (.i(en), .o(q));\n  cw c0 (.p(i.slave));\n  assign r = i.b[0];\nendmodule\n" + S + WRITER,
        },
        "assign i.b = a;",
    ),
}


def status(tmp_path, case, new):
    files, old = CASES[case]
    design = Design(tmp_path / "d", {**files, "top": TOP})
    vet = design.vet()
    design.replace(vet, "m", old.encode(), old.replace("= a;", new).encode())
    result = vet.finish()
    got = [r for r in result.equivalence if r.module == "m"]
    assert len(got) == 1, result.report()
    return got[0].status, result.report()


@needs_yosys
@pytest.mark.parametrize("case", sorted(CASES))
def test_a_changed_driver_is_never_proved(tmp_path, case):
    """TD1, TD2."""
    got, report = status(tmp_path, case, "= ~a;")
    assert got != "proved", report


@needs_yosys
@pytest.mark.parametrize("case", sorted(CASES))
def test_a_harmless_edit_is_never_refuted(tmp_path, case):
    """TD3."""
    got, report = status(tmp_path, case, "= a & a;")
    assert got != "refuted", report


@needs_yosys
def test_one_driver_keeps_the_boxes(tmp_path):
    """TD4: the child is a box, so a harmless edit next to it is proved."""
    files = {
        "m": HEAD + "  logic [7:0] t;\n  assign t = a;\n  s s0 (.i(en), .o(q));\n  assign r = t[0];\nendmodule\n" + S,
        "top": TOP,
    }
    design = Design(tmp_path / "d", files)
    vet = design.vet()
    design.replace(vet, "m", b"assign t = a;", b"assign t = a & a;")
    result = vet.finish()
    assert [r.status for r in result.equivalence if r.module == "m"] == ["proved"], result.report()


@needs_yosys
def test_two_tri_state_drivers_that_fight_are_never_proved(tmp_path):
    """TD5."""
    m = (
        "module m (input logic en, input logic [7:0] a, output logic r, output logic q);\n  tri [7:0] t;\n"
        "  assign t = en ? a : 'z;\n  assign t = ~en ? ~a : 'z;\n  assign r = t[0];\n  assign q = en;\nendmodule\n"
    )
    design = Design(tmp_path / "d", {"m": m, "top": TOP})
    vet = design.vet()
    design.replace(vet, "m", b"assign t = ~en ? ~a : 'z;", b"assign t = (en | ~en) ? ~a : 'z;")
    result = vet.finish()
    assert [r.status for r in result.equivalence if r.module == "m"] != ["proved"], result.report()


LOG = (
    "Warning: multiple conflicting drivers for m.\\t [3]:\n    port Y[3] of cell $1 ($buf)\n    module input u0.o[3]\n"
)


def test_a_conflict_is_read_from_the_log():
    """TD6: the form that Yosys writes."""
    assert equiv._two_drivers(LOG) is not None


@pytest.mark.parametrize(
    "log",
    [
        LOG.replace("    port", "\tport").replace("    module", "\tmodule"),
        "Warning: multiple conflicting drivers for m.t [3]: port Y[3] of cell $1 ($buf) / module input u0.o[3]\n",
        "Warning: multiple conflicting drivers for something else\n",
    ],
    ids=["tabs", "one-line", "no-drivers"],
)
def test_a_conflict_that_cannot_be_read_is_one(log):
    """TD6: any other form counts as a conflict."""
    assert equiv._two_drivers(log) is not None
