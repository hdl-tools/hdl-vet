"""Names that only one configuration has: what the review found (issues #101 and #102).

The review of rules D1 to D5 (test_conditional_names.py) ran without Yosys. For each finding it
loaded the edited design again with the other define. It found eight edits that the sign-off
called ok and that do not compile, or change their meaning, in the other configuration, and one
wrong refusal. Rule D3 knew three kinds of name, found them by the first token of their
statement, and kept them in one flat set.

RULES

D6   A name of an expression is looked up as the compiler looks it up from the module, and what
     counts is where its declaration stands, whatever it declares: a net or a variable (also the
     second name of one statement), a port, a parameter or a localparam, a function, a type, a
     constant of an enum, an instance. When the declaration stands inside a conditional
     directive, the call is refused as D3 says. A directive that opens in front of the module
     header counts.
D7   A name of the module that is declared outside every directive is taken, also when a
     function or a generate block inside a directive declares a local name with the same
     spelling.
D8   Every argument that an operation writes as an expression or as a value is looked at: the
     value of `set_param`, and the `connect=` and `set_params=` of `replace_module`, as well as
     the arguments that D3 names.
D9   An `include` in directive-disabled text hides names as a macro does: D1 holds for it.
D10  `remove_instance` asks the same guard as the other removals: an instance whose name
     directive-disabled text holds is not removed, and D1 holds for it.

STATED LIMITS

- D6 follows the declaration that the loaded configuration resolves a name to. A name that
  resolves to nothing there (a mistake of the script) is left to the diagnostics of the sign-off.
- D8 does not cover `insert_cell_on_net(params=...)` by a test here: the values go the way of
  `set_param`.
- A directive that wraps the whole module (an include guard) does not count for D6. A guard
  around a part of a file counts, and a name declared there is refused.
- D6 looks at every set of parameter values that the design elaborates: a name is refused when
  one of them declares it inside a directive.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import CORE, FILES, RST_SYNC, Design, statuses

WHY = "covered by the test tb_core"
FLOATING = "  logic       floating;\n"
TIMER_LINE = "  timer u_timer ("


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def design_with(tmp_path: Path, core: str, define: str | None = "E", more: dict[str, str] | None = None) -> Design:
    design = Design(tmp_path / "design", {**FILES, **(more or {}), "core": core})
    if define:
        design.filelist.write_bytes(f"+define+{define}\n".encode() + design.filelist.read_bytes())
    return design


def region(text: str) -> str:
    return CORE.replace(FLOATING, FLOATING + "`ifdef E\n" + text + "`endif\n")


def refused(design: Design, call, op: str, name: str | None) -> str:
    vet = Vet(Session(design.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        call(vet)
    message = str(caught.value)
    assert message.startswith(f"{op} core"), message
    if name is not None:
        assert repr(name) in message and "configuration" in message, message
    assert design.changed(vet) == set()
    assert statuses(vet) == []
    return message


def assign(expr: str, waiver: str | None = None):
    return lambda vet: vet.module("core").add_assign("floating", expr, waiver=waiver)


# --- D6: whatever the name declares -----------------------------------------------------------------

KINDS = {
    "the-second-name-of-a-statement": (
        CORE.replace(FLOATING, FLOATING + "  logic x0,\n`ifdef E\n  src,\n`endif\n  x1;\n"),
        "src",
        "src",
        None,
    ),
    "a-localparam": (region("  localparam logic LP = 1'b1;\n"), "LP", "LP", None),
    "a-parameter-of-the-body": (region("  parameter logic PP = 1'b1;\n"), "PP", "PP", None),
    "a-function": (
        region("  function automatic logic fn(input logic a);\n    return ~a;\n  endfunction\n"),
        "fn(en_i[0])",
        "fn",
        WHY,
    ),
    "a-type": (region("  typedef logic tb_t;\n"), "tb_t'(en_i[0])", "tb_t", WHY),
    "a-constant-of-an-enum": (region("  typedef enum logic {EA, EB} e_t;\n"), "EB", "EB", None),
    "an-instance": (
        region(
            "  logic       spare_irq;\n"
            "  timer u_t2 (.clk_i(clk_i), .rst_ni(rst_ni), .en_i(en_i[1]), .count_o(), .irq_o(spare_irq));\n"
        ),
        "u_t2.irq_o",
        "u_t2",
        WHY,
    ),
}


@pytest.mark.parametrize("kind", KINDS)
def test_a_name_declared_inside_a_directive_is_refused_whatever_it_declares(tmp_path, kind):
    core, expr, name, waiver = KINDS[kind]
    del waiver  # every case gets a waiver: without Yosys a name that is no plain net counts as logic
    refused(design_with(tmp_path, core), assign(expr, WHY), "add_assign", name)


def test_a_port_of_a_header_that_a_directive_chooses_is_refused(tmp_path):
    core = CORE.replace(
        "module core (\n", "`ifdef E\nmodule core (input logic xq_i,\n`else\nmodule core (\n`endif\n", 1
    )
    refused(design_with(tmp_path, core), assign("xq_i"), "add_assign", "xq_i")


# --- D7 ---------------------------------------------------------------------------------------------

LOCALS = {
    "a-local-of-a-function": (
        "  function automatic logic fx(input logic a);\n"
        "    logic seen;\n    seen = a;\n    return seen;\n  endfunction\n"
    ),
    "a-local-of-a-generate-block": "  if (1) begin : g\n    logic seen;\n    assign seen = en_i[0];\n  end\n",
}


@pytest.mark.parametrize("local", LOCALS)
def test_a_name_of_the_module_is_taken_beside_a_local_name_inside_a_directive(tmp_path, local):
    design = design_with(tmp_path, region(LOCALS[local]))
    vet = Vet(Session(design.filelist, top="top"))
    vet.module("core").add_assign("floating", "seen")
    assert statuses(vet) == [("add_assign", "core", "applied")]


# --- D8: every argument that is written -------------------------------------------------------------

WIDTH = region("  localparam int W = 4;\n")
SYNC2 = RST_SYNC.replace("module rst_sync ", "module rst_sync2 ").replace(
    "  input  logic rst_ni,\n", "  input  logic rst_ni,\n  input  logic extra_i,\n"
)


def test_the_value_of_set_param_is_looked_at(tmp_path):
    def call(vet: Vet) -> None:
        vet.module("core").instance("u_sync").set_param("STAGES", "W", 2, waiver=WHY)

    refused(design_with(tmp_path, WIDTH), call, "set_param", "W")


@pytest.mark.parametrize(
    ("options", "name"),
    [({"connect": {"extra_i": "src"}}, "src"), ({"connect": {"extra_i": "1'b0"}, "set_params": {"STAGES": "W"}}, "W")],
)
def test_the_maps_of_replace_module_are_looked_at(tmp_path, options, name):
    core = region("  logic       src;\n  assign src = en_i[0];\n  localparam int W = 4;\n")
    design = design_with(tmp_path, core)
    cell = design.root / "cells" / "rst_sync2.sv"
    cell.parent.mkdir()
    cell.write_bytes(SYNC2.encode())

    def call(vet: Vet) -> None:
        vet.add_file(cell)
        vet.module("core").instance("u_slow").replace_module("rst_sync2", waiver=WHY, **options)

    vet = Vet(Session(design.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        call(vet)
    message = str(caught.value)
    assert message.startswith("replace_module core"), message
    assert repr(name) in message and "configuration" in message, message
    assert design.changed(vet) == set()


# --- D9: an include in disabled text ----------------------------------------------------------------


def test_an_include_in_disabled_text_hides_names_as_a_macro_does(tmp_path):
    core = CORE.replace(FLOATING, FLOATING + '`ifdef EXTRA\n  `include "extra.svh"\n`endif\n')
    design = design_with(tmp_path, core, define=None)
    (design.root / "rtl" / "extra.svh").write_bytes(b"  logic hidden;\n")
    message = refused(design, lambda vet: vet.module("core").add_wire("hidden"), "add_wire", None)
    assert "`ifdef EXTRA" in message, message


# --- D10: remove_instance ---------------------------------------------------------------------------

SPARE = "  timer u_spare (.clk_i(clk_i), .rst_ni(rst_ni), .en_i(en_i[1]), .count_o(), .irq_o());\n"
READERS = {
    "by-its-name": "`ifdef EXTRA\n  logic q_x;\n  assign q_x = u_spare.irq_o;\n`endif\n",
    "by-a-macro": "`ifdef EXTRA\n  logic q_x;\n  assign q_x = `RI.irq_o;\n`endif\n",
}


@pytest.mark.parametrize("reader", READERS)
def test_an_instance_that_disabled_text_reads_is_not_removed(tmp_path, reader):
    core = CORE.replace("module core (", "`define RI u_spare\nmodule core (", 1).replace(
        TIMER_LINE, SPARE + READERS[reader] + TIMER_LINE
    )
    design = design_with(tmp_path, core, define=None)
    message = refused(design, lambda vet: vet.module("core").remove_instance("u_spare"), "remove_instance", None)
    assert "`ifdef EXTRA" in message, message


def test_an_instance_that_no_disabled_text_reads_is_removed_as_before(tmp_path):
    core = CORE.replace(TIMER_LINE, SPARE + TIMER_LINE)
    design = design_with(tmp_path, core, define=None)
    vet = Vet(Session(design.filelist, top="top"))
    vet.module("core").remove_instance("u_spare")
    assert [(op, status) for op, _, status in statuses(vet)] == [("remove_instance", "applied")]
