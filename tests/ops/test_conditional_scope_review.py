"""Names that only one configuration has: what the second review found (issues #101 and #102).

The second review took the build of rules D6 to D10 (test_conditional_names_review.py). The eight
findings of the first review were closed. It found thirteen more edits that the sign-off called
ok and that do not compile in the other configuration. They are of three kinds. The lookup took
the first name of each part of the expression and looked in the body of the module only. The
place of a declaration was judged in its own file only. And three arguments were not looked at.

RULES

D11  Every name that the expression uses counts, wherever the compiler finds its declaration: in
     the module, in a package, in front of the module in its file, in a struct type (a field), in
     another module (the last part of a hierarchical name). The call is refused when that
     declaration stands inside a conditional directive.
D12  A name that reaches the module through an `import` that stands inside a conditional
     directive is refused.
D13  The place of a declaration counts through an include and through a macro: a declaration in a
     file whose `include` line stands inside a conditional directive is refused, and so is a
     declaration that a macro makes whose text holds a conditional directive.
D14  An include guard is no conditional directive for these rules: `ifndef NAME` with
     `define NAME` as the first thing in it. A name from a guarded package is taken.
D15  The width of `add_wire` and of `add_port` and the default of `add_param` are arguments that
     are written as an expression: D3 and D6 to D13 hold for them.

STATED LIMITS

- A name that every configuration declares, but that another configuration finds somewhere else,
  is not seen. A localparam in front of the module and one of the same name in disabled text of
  the body give the loaded configuration one value and the other configuration another. This is
  the limit of D3 on another meaning.
- D13 is allowed to refuse more than it must: an implementation can refuse every name that a
  macro declares, when it cannot tell whether the text of the macro holds a directive.
- D14 trusts the form of the guard. A guard whose name the file list defines is a real
  condition, and it is not seen.
- Not looked at: the `default=` of `propagate_param`, the `keep=` and the `enable=` of
  `override_net`, the `was=` of `replace_expr`. The first writes a value that the script gives as
  a number in every use that the tests know. The others name things that must exist in the
  loaded configuration and are compared, not written as new text outside a directive, except
  `enable=`, which is open.

THE THIRD REVIEW

A third review took the build of D11 to D15. All earlier findings were closed. It found ten more
wrong ok and two wrong refusals. Three rules come from it, and one class is a stated limit.

D16  Every part of a path counts, and an index in the path does not hide what follows it:
     `u_arr[0].x`, `g[0].x`, `s[0].b`, and the middle part of `u_m.u_b.x`.
D17  The `type=` text of `add_wire`, `add_port` and `add_param` is an argument that is written:
     D15 holds for it.
D18  A name that an import outside every directive brings is taken, also when a second import of
     the same package stands inside a directive.

- STATED LIMIT, open as an issue: the name of a port, a parameter or a module of ANOTHER module
  is no expression, and it is not looked at. `connect` to a port, `set_param` and
  `propagate_param` of a parameter, and `replace_module` to a module that only one configuration
  declares are accepted, and the other configuration does not compile.
- STATED LIMIT: a guard with another directive between its `ifndef` and its `define` is no guard
  for D14, and a name from such a file is refused.

THE FOURTH REVIEW

A fourth, narrow review took the build of D16 to D18. It found four more wrong ok and one wrong
refusal.

D19  An import counts as outside for D18 only when it reaches the module: it stands in the module
     itself, not inside a function or a generate block of it, or in front of the module at the
     level of the file. An import of another module, of a package, or of a file that is included
     inside a directive does not count.
D20  No spelling of a name hides it: a name such as `_k` or `_v` is looked at as any other.
D21  A built-in method of a value that is no struct is no field, and it is taken: `ev.next()`.

- STATED LIMIT: a field of a struct counts only at the end of a path of names (`s.b`, `s[0].b`).
  A field that an expression reaches through parentheses, a call, a cast, the key of an
  assignment pattern, or a constant of a package (`(s).b`, `f(x).b`, `pkg::PS.b`) is not looked
  at.
- NOT REVIEWED: the build of D19 to D21 had no review of its own. The planner checked it with
  the tests of this file.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import CORE, FILES, TIMER, Design, statuses

WHY = "covered by the test tb_core"
FLOATING = "  logic       floating;\n"
PKG = "package pkg;\n  localparam logic PC = 1'b1;\n  localparam int PW = 2;\nendpackage\n"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def design_with(tmp_path: Path, core: str = CORE, first: dict[str, str] | None = None, **other: str) -> Design:
    design = Design(tmp_path / "design", {**(first or {}), **FILES, **other, "core": core})
    design.filelist.write_bytes(b"+define+E\n" + design.filelist.read_bytes())
    return design


def body(text: str) -> str:
    return CORE.replace(FLOATING, FLOATING + text)


def refused(design: Design, call, op: str = "add_assign") -> str:
    vet = Vet(Session(design.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        call(vet)
    message = str(caught.value)
    assert message.startswith(f"{op} core"), message
    assert "configuration" in message, message
    assert design.changed(vet) == set()
    assert statuses(vet) == []
    return message


def assign(expr: str):
    return lambda vet: vet.module("core").add_assign("floating", expr, waiver=WHY)


def taken(design: Design, call, op: str) -> None:
    vet = Vet(Session(design.filelist, top="top"))
    call(vet)
    assert [(done, status) for done, _, status in statuses(vet)] == [(op, "applied")]


# --- D11: wherever the declaration is ---------------------------------------------------------------

MEMBER = PKG.replace("  localparam logic PC", "`ifdef E\n  localparam logic PC").replace(
    "  localparam int PW", "`endif\n  localparam int PW"
)
WHOLE = "`ifdef E\n" + PKG + "`endif\n"
UNIT = CORE.replace("module core (", "`ifdef E\nlocalparam logic UC = 1'b1;\n`endif\nmodule core (", 1)
FIELD = body(
    "  typedef struct packed {\n    logic a;\n`ifdef E\n    logic b;\n`endif\n  } s_t;\n  s_t s;\n  assign s = '0;\n"
)
CHILD = TIMER.replace("endmodule", "`ifdef E\n  logic extra;\n  assign extra = en_i;\n`endif\nendmodule")
OUTSIDE = {
    "a-member-of-a-package": (CORE, {"pkg": MEMBER}, {}, "pkg::PC"),
    "a-package": (CORE, {"pkg": WHOLE}, {}, "pkg::PC"),
    "an-item-in-front-of-the-module": (UNIT, {}, {}, "UC"),
    "a-field-of-a-struct": (FIELD, {}, {}, "s.b"),
    "a-signal-of-a-child": (CORE, {}, {"timer": CHILD}, "u_timer.extra"),
    "an-index": (UNIT, {}, {}, "en_i[UC]"),
}


@pytest.mark.parametrize("where", OUTSIDE)
def test_a_name_is_refused_wherever_its_declaration_stands_inside_a_directive(tmp_path, where):
    core, first, other, expr = OUTSIDE[where]
    refused(design_with(tmp_path, core, first, **other), assign(expr))


# --- D12: an import inside a directive --------------------------------------------------------------

IMPORTS = {"all": "`ifdef E\n  import pkg::*;\n`endif\n", "one": "`ifdef E\n  import pkg::PC;\n`endif\n"}


@pytest.mark.parametrize("form", IMPORTS)
def test_a_name_of_an_import_inside_a_directive_is_refused(tmp_path, form):
    refused(design_with(tmp_path, body(IMPORTS[form]), {"pkg": PKG}), assign("PC"))


def test_such_a_name_is_refused_as_a_value_too(tmp_path):
    def call(vet: Vet) -> None:
        vet.module("core").instance("u_sync").set_param("STAGES", "PW", 2, waiver=WHY)

    refused(design_with(tmp_path, body(IMPORTS["all"]), {"pkg": PKG}), call, "set_param")


def test_a_name_of_an_import_outside_every_directive_is_taken(tmp_path):
    design = design_with(tmp_path, body("  import pkg::*;\n`ifdef E\n  logic other;\n`endif\n"), {"pkg": PKG})
    taken(design, assign("PC"), "add_assign")


# --- D13: through an include and through a macro ----------------------------------------------------


def test_a_declaration_of_a_file_included_inside_a_directive_is_refused(tmp_path):
    design = design_with(tmp_path, body('`ifdef E\n  `include "inc_src.svh"\n`endif\n'))
    (design.root / "rtl" / "inc_src.svh").write_bytes(b"  logic isrc;\n  assign isrc = en_i[0];\n")
    refused(design, assign("isrc"))


def test_a_declaration_of_a_macro_that_holds_a_directive_is_refused(tmp_path):
    macro = "`define DECL \\\n`ifdef E \\\n  logic src; assign src = en_i[0]; \\\n`endif\n"
    core = body("  `DECL\n").replace("module core (", macro + "module core (", 1)
    refused(design_with(tmp_path, core), assign("src"))


# --- D14: an include guard --------------------------------------------------------------------------

GUARDED = "`ifndef PKG_SV\n`define PKG_SV\n" + PKG + "`endif\n"


@pytest.mark.parametrize("expr", ["pkg::PC", "en_i[pkg::PW - 2]"])
def test_a_name_of_a_guarded_package_is_taken(tmp_path, expr):
    taken(design_with(tmp_path, CORE, {"pkg": GUARDED}), assign(expr), "add_assign")


# --- D15: the width and the default -----------------------------------------------------------------

HEADER = CORE.replace("module core (", "module core #(\n`ifdef E\n  parameter int HW = 1\n`endif\n) (", 1)
WRITTEN = {
    "add_wire": lambda vet: vet.module("core").add_wire("nw", width="HW"),
    "add_port": lambda vet: vet.module("core").add_port("np_i", "input", width="HW"),
}


@pytest.mark.parametrize("op", WRITTEN)
def test_the_width_and_the_default_are_looked_at(tmp_path, op):
    message = refused(design_with(tmp_path, HEADER), WRITTEN[op], op)
    assert "'HW'" in message, message


def test_the_default_of_a_parameter_is_looked_at(tmp_path):
    """The header of this test has no directive: the older guard on a header with one does not answer."""
    message = refused(design_with(tmp_path, UNIT), lambda vet: vet.module("core").add_param("NP", "UC"), "add_param")
    assert "'UC'" in message, message


@pytest.mark.parametrize("op", ["add_wire", "add_port"])
def test_a_width_of_a_parameter_that_every_configuration_has_is_taken(tmp_path, op):
    core = CORE.replace("module core (", "module core #(\n  parameter int HW = 1\n) (", 1)
    taken(design_with(tmp_path, core), WRITTEN[op], op)


# --- D16: every part of a path, also behind an index ------------------------------------------------

LEAF = "module leaf;\n`ifdef E\n  logic x;\n  assign x = 1'b1;\n`endif\nendmodule\n"
LEAF2 = "module leaf2;\n  logic x;\n  assign x = 1'b1;\nendmodule\n"
MID = "module mid;\n`ifdef E\n  leaf2 u_b ();\n`endif\nendmodule\n"
PATHS = {
    "an-array-of-instances": (body("  leaf u_arr [1:0] ();\n"), {"leaf": LEAF}, "u_arr[0].x"),
    "an-instance-in-the-middle": (body("  mid u_m ();\n"), {"leaf2": LEAF2, "mid": MID}, "u_m.u_b.x"),
    "a-pass-of-a-loop": (
        body(
            "  for (genvar i = 0; i < 2; i++) begin : g\n"
            "`ifdef E\n    logic x;\n    assign x = en_i[i];\n`endif\n  end\n"
        ),
        {},
        "g[0].x",
    ),
    "an-array-of-structs": (
        body(
            "  typedef struct packed {\n    logic a;\n`ifdef E\n    logic b;\n`endif\n  } s_t;\n"
            "  s_t s [2];\n  assign s[0] = '0;\n  assign s[1] = '0;\n"
        ),
        {},
        "s[0].b",
    ),
}


@pytest.mark.parametrize("path", PATHS)
def test_every_part_of_a_path_counts_also_behind_an_index(tmp_path, path):
    core, first, expr = PATHS[path]
    refused(design_with(tmp_path, core, first), assign(expr))


def test_a_path_with_an_index_that_every_configuration_has_is_taken(tmp_path):
    leaf = "module leaf;\n  logic x;\n  assign x = 1'b1;\n`ifdef E\n  logic other;\n`endif\nendmodule\n"
    design = design_with(tmp_path, body("  leaf u_arr [1:0] ();\n"), {"leaf": leaf})
    taken(design, assign("u_arr[0].x"), "add_assign")


# --- D17: the type text -----------------------------------------------------------------------------

TYPED = CORE.replace("module core (", "`ifdef E\ntypedef logic [3:0] w_t;\n`endif\nmodule core (", 1)
TYPES = {
    "add_wire": lambda vet: vet.module("core").add_wire("nw", type="w_t"),
    "add_port": lambda vet: vet.module("core").add_port("np_i", "input", type="w_t"),
    "add_param": lambda vet: vet.module("core").add_param("NP", 0, type="w_t"),
}


@pytest.mark.parametrize("op", TYPES)
def test_the_type_text_is_looked_at(tmp_path, op):
    message = refused(design_with(tmp_path, TYPED), TYPES[op], op)
    assert "'w_t'" in message, message


def test_a_type_that_every_configuration_has_is_taken(tmp_path):
    core = CORE.replace("module core (", "typedef logic [3:0] w_t;\nmodule core (", 1)
    taken(design_with(tmp_path, core), TYPES["add_wire"], "add_wire")


# --- D18: two imports -------------------------------------------------------------------------------


def test_a_name_of_an_import_outside_is_taken_beside_one_inside_a_directive(tmp_path):
    core = body("  import pkg::*;\n`ifdef E\n  import pkg::PC;\n`endif\n")
    taken(design_with(tmp_path, core, {"pkg": PKG}), assign("PC"), "add_assign")


# --- D19 to D21: the fourth review ------------------------------------------------------------------

REACH = {
    "another-module": ("module other;\n  import pkg::*;\nendmodule\n", ""),
    "a-package": ("package pkg2;\n  import pkg::*;\nendpackage\n", ""),
    "a-function": ("", "  function automatic logic fx();\n    import pkg::*;\n    return 1'b0;\n  endfunction\n"),
    "a-generate-block": ("", "  if (1) begin : gb\n    import pkg::*;\n  end\n"),
}


@pytest.mark.parametrize("place", REACH)
def test_an_import_that_does_not_reach_the_module_does_not_count(tmp_path, place):
    front, inside = REACH[place]
    core = body(inside + IMPORTS["one"]).replace("module core (", front + "module core (", 1)
    refused(design_with(tmp_path, core, {"pkg": PKG}), assign("PC"))


def test_an_import_of_a_file_included_inside_a_directive_does_not_count(tmp_path):
    design = design_with(tmp_path, body('`ifdef E\n  `include "imp.svh"\n`endif\n'), {"pkg": PKG})
    (design.root / "rtl" / "imp.svh").write_bytes(b"  import pkg::PC;\n")
    refused(design, assign("PC"))


@pytest.mark.parametrize("name", ["_k", "_v", "_x", "_e"])
def test_no_spelling_hides_a_name(tmp_path, name):
    core = body(f"`ifdef E\n  logic {name};\n  assign {name} = en_i[0];\n`endif\n")
    message = refused(design_with(tmp_path, core), assign(name))
    assert repr(name) in message, message


def test_no_spelling_hides_a_type(tmp_path):
    core = CORE.replace("module core (", "`ifdef E\ntypedef logic [3:0] _v;\n`endif\nmodule core (", 1)
    refused(design_with(tmp_path, core), lambda vet: vet.module("core").add_wire("nw", type="_v"), "add_wire")


def test_a_method_of_an_enum_is_taken(tmp_path):
    core = body("  typedef enum logic [1:0] {EA, EB} e_t;\n  e_t ev;\n  assign ev = EA;\n")
    taken(design_with(tmp_path, core), assign("ev.next() == EA"), "add_assign")
