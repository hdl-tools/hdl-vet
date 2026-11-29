"""Names that only one configuration has (issues #101 and #102).

A conditional directive (`ifdef`) gives a module two texts. hdl-vet loads one configuration. An
edit that is right for it can break the other one, and the sign-off of the loaded configuration
says ok. Two ways were left open after the guards of #94.

#101, a name that the tool cannot see. The names of disabled text are read from its tokens, and
a macro in disabled text is not expanded:

    `define NM hidden
    `ifdef EXTRA
      logic `NM;
    `endif

`add_wire("hidden")` was accepted. With EXTRA the module declares `hidden` twice.

#102, a name that the tool reads. An expression argument can name a signal that only the active
branch of a directive declares:

    `ifdef E
      logic src;  assign src = ...;
    `else
      logic src_other; ...
    `endif

Loaded with E, `add_assign("probe", "src")` writes `assign probe = src;` into text that no
directive guards. Without E the module names a signal that does not exist.

OWNER DECISIONS (2026-11-29)

- #101: an operation that adds or removes a name in a module that has a macro usage inside
  directive-disabled text is refused, whatever the names are.
- #102: an expression that names a signal whose declaration lies inside a conditional directive
  is refused when the text that is written lies outside that directive.

RULES

D1  A module whose directive-disabled text holds a macro usage has names that cannot be listed.
    Every call that asks whether a name is free or safe there (the additions, the removals,
    `add_assign`, `override_net`, `insert_cell_on_net`, `replace_expr`) is refused with
    `VetError`. The message starts with the operation and the module, says "macro", and names
    the directive.
D2  Nothing else changes: a macro in enabled text, a macro outside the module, and disabled
    text with no macro in it are handled as before (a name of disabled text is refused by name,
    every other name is taken).
D3  A name that an expression argument reads must be declared in every configuration. When the
    declaration of a net, a variable or a port that the expression names lies inside a
    conditional directive, the call is refused with `VetError`. The message starts with the
    operation and the module, names the signal and the directive, and says "configuration".
    This holds for `add_assign`, `override_net` (the value), `Instance.connect`, `replace_expr`
    and the `connect=` of `insert_cell_on_net`.
D4  A name that is declared outside every conditional directive is taken as before, also when
    the module has directives elsewhere.
D5  A refused call writes nothing and leaves no record.

STATED LIMITS

- D3 does not look at where the text is written. An expression that names such a signal is
  refused also when the statement that gets it lies inside the same directive, where it would
  be right. Use a raw splice there.
- D3 follows declarations. A name that every configuration declares, but with another meaning
  in each (another width, another driver), is not seen.
- D1 refuses more than it must: a macro in disabled text that makes no name is refused too.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import CORE, FILES, Design, statuses, with_enable

WHY = "covered by the test tb_core"
FLOATING = "  logic       floating;\n"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def design_with(tmp_path: Path, core: str, define: str | None = None) -> Design:
    design = Design(tmp_path / "design", {**FILES, "core": core})
    if define:
        design.filelist.write_bytes(f"+define+{define}\n".encode() + design.filelist.read_bytes())
    return design


def refused(design: Design, call, op: str) -> str:
    vet = Vet(Session(design.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        call(vet)
    message = str(caught.value)
    assert message.startswith(f"{op} core"), message
    assert design.changed(vet) == set()
    assert [status for status in statuses(vet) if status[0] == op] == []
    return message


# --- D1: a macro in disabled text -------------------------------------------------------------------

HIDDEN = CORE.replace("module core (", "`define NM hidden\nmodule core (", 1).replace(
    FLOATING, FLOATING + "`ifdef EXTRA\n  logic `NM;\n`endif\n"
)
NAMING = {
    "add_wire": lambda vet: vet.module("core").add_wire("hidden"),
    "add_wire-other": lambda vet: vet.module("core").add_wire("fresh"),
    "add_port": lambda vet: vet.module("core").add_port("fresh_i", "input"),
    "add_param": lambda vet: vet.module("core").add_param("FRESH", 1),
    "remove_wire": lambda vet: vet.module("core").remove_wire("floating"),
    "add_assign": lambda vet: vet.module("core").add_assign("floating", "en_i[0]"),
    "replace_expr": lambda vet: vet.module("core").replace_expr("rst_o", "rst_slow_n", waiver=WHY),
}


@pytest.mark.parametrize("call", NAMING)
def test_a_module_with_a_macro_in_disabled_text_is_not_edited_by_name(tmp_path, call):
    message = refused(design_with(tmp_path, HIDDEN), NAMING[call], call.split("-")[0])
    assert "macro" in message and "`ifdef EXTRA" in message, message


def test_the_port_that_an_override_needs_is_refused_there_too(tmp_path):
    """`override_net` needs an enable, and the port for it cannot be punched into such a module."""
    design = design_with(tmp_path, HIDDEN)
    vet = Vet(Session(design.filelist, top="top"))
    with pytest.raises(VetError, match="macro"):
        with_enable(vet)
    assert design.changed(vet) == set()


# --- D2: what does not change -----------------------------------------------------------------------

ENABLED = CORE.replace("module core (", "`define NM shown\nmodule core (", 1).replace(
    FLOATING, FLOATING + "  logic `NM;\n"
)
PLAIN = CORE.replace(FLOATING, FLOATING + "`ifdef EXTRA\n  logic hidden;\n`endif\n")
OUTSIDE = CORE.replace("module core (", "`define NM hidden\n`ifdef EXTRA\n`define OTHER `NM\n`endif\nmodule core (", 1)


@pytest.mark.parametrize("core", [ENABLED, PLAIN, OUTSIDE], ids=["a-macro-in-enabled-text", "no-macro", "outside"])
def test_another_module_is_edited_as_before(tmp_path, core):
    design = design_with(tmp_path, core)
    vet = Vet(Session(design.filelist, top="top"))
    vet.module("core").add_wire("fresh")
    assert statuses(vet) == [("add_wire", "core", "applied")]
    assert vet.finish().ok


def test_a_name_of_disabled_text_is_still_refused_by_name(tmp_path):
    message = refused(design_with(tmp_path, PLAIN), lambda vet: vet.module("core").add_wire("hidden"), "add_wire")
    assert "'hidden'" in message and "disabled by" in message, message


# --- D3: a name that only one configuration declares ------------------------------------------------

BRANCHES = CORE.replace(
    FLOATING,
    FLOATING
    + "`ifdef E\n  logic       src;\n  assign src = en_i[0];\n"
    + "`else\n  logic       src_other;\n  assign src_other = en_i[1];\n`endif\n",
)
READING = {
    "add_assign": lambda vet: vet.module("core").add_assign("floating", "src"),
    "add_assign-in-an-expression": lambda vet: vet.module("core").add_assign("floating", "en_i[1] & src", waiver=WHY),
    "connect": lambda vet: vet.module("core").instance("u_timer").connect("en_i", "src"),
    "replace_expr": lambda vet: vet.module("core").replace_expr("rst_o", "rst_sync_n & src", waiver=WHY),
}


@pytest.mark.parametrize("call", READING)
def test_an_expression_that_names_a_signal_of_one_configuration_is_refused(tmp_path, call):
    message = refused(design_with(tmp_path, BRANCHES, "E"), READING[call], call.split("-")[0])
    assert "'src'" in message and "`ifdef E" in message and "configuration" in message, message


def test_the_value_of_an_override_is_refused_too(tmp_path):
    design = design_with(tmp_path, BRANCHES, "E")
    vet = Vet(Session(design.filelist, top="top"))
    core = with_enable(vet)
    before = (design.changed(vet), statuses(vet))
    with pytest.raises(VetError) as caught:
        core.override_net("rst_sync_n", "src", enable="test_en_i", waiver=WHY)
    message = str(caught.value)
    assert message.startswith("override_net core"), message
    assert "'src'" in message and "`ifdef E" in message and "configuration" in message, message
    assert (design.changed(vet), statuses(vet)) == before


def test_the_signal_of_the_else_branch_is_refused_in_the_other_configuration(tmp_path):
    def call(vet: Vet) -> None:
        vet.module("core").add_assign("floating", "src_other")

    message = refused(design_with(tmp_path, BRANCHES), call, "add_assign")
    assert "'src_other'" in message and "configuration" in message, message


# --- D4 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("expr", ["en_i[0]", "seen", "rst_sync_n", "1'b0"])
def test_a_name_that_every_configuration_declares_is_taken(tmp_path, expr):
    design = design_with(tmp_path, BRANCHES, "E")
    vet = Vet(Session(design.filelist, top="top"))
    vet.module("core").add_assign("floating", expr)
    assert statuses(vet) == [("add_assign", "core", "applied")]
    assert vet.finish().ok
