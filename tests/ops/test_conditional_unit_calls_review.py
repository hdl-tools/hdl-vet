"""A `$unit::` name that the compilation unit imports in one configuration (issue #195, the review).

The review of D63 and D64 (test_conditional_unit_calls.py) found one wrong accept, older than the change.
The compilation unit imports a package inside `` `ifdef E ``. `$unit::Q` and `$unit::pf()` resolve through
that import to `pk::Q` and `pk::pf`, whose declarations stand outside every directive, and the import itself
was not looked at. Without `E` the edited text does not compile. The bare `Q` is refused already.

RULES

D65 A `$unit::` name is judged as a bare name of the compilation unit: when it resolves through an import,
    the import counts, and an import inside a conditional directive refuses the call (with an explicit
    import `import pk::Q;` and with a wildcard import `import pk::*;`).

The second review of D65 found three more wrong accepts of the same family:

D66 For a `$unit::` name only the imports of the compilation unit count, not an import inside the module:
    `$unit::` looks in the unit alone. A module with a plain `import pk::*;` under a unit that imports
    `pk` only inside `ifdef E` refuses `$unit::Q`; the bare `Q` is taken there, for the module's own
    import gives it in every configuration.
D67 An import counts as conditional also when a macro whose text holds a conditional directive makes it,
    as a declaration does.
D68 An import counts when the package it names gives the name through an `export`: a conditional
    `import pk2::*;` where `pk2` has `export pk::*;` refuses `Q` and `$unit::Q`.

The third review found one wrong accept that D68 made, and two older ones of the same family:

D69 Only an import of the package that declares the name, or an import that gives the name through an
    `export` of the imported package, makes the name plain. A package that imports the name and does not
    export it gives nothing: a plain `import pn::*;` (pn imports pk, no export) beside a conditional
    `import pk::*;` refuses `Q` (main refused it; D68 took it).
D70 An import or an export inside a package counts with its directive: a plain `import pc::*;` where
    `pc` imports and exports `pk` only inside `ifdef E`, or exports it only there, refuses `Q` and
    `$unit::Q`.

The fourth review found one more wrong accept of the family, older than this change:

D71 An export counts also when it names the declaring package while the import before it names a package
    on the way: `px` with `import pk2::*; export pk::*;` (pk2 exports pk) gives `Q`, so a conditional
    `import px::*;` refuses `Q` and `$unit::Q`. The same for `export pk::Q` after `import pk2::Q`.

The fifth review found that an export of a name that the package never uses gives nothing (the compiler
exports only a name that the package uses), yet it made the name plain:

D72 A chain of imports and exports may add a refusal, never take one away. Only a plain import of the
    declaring package itself makes the name plain beside a conditional import. A plain `import pu::*;`
    (pu imports and exports pk, and uses nothing of it) beside a conditional `import pk::*;` refuses `Q`
    and `$unit::Q`, as main refuses `Q`.

STATED LIMITS

- D72 refuses some texts that compile in both configurations: a plain `import px::*;`, where `px` does
  give `Q` through its export, beside a conditional `import pk::*;`. Main refuses the bare `Q` there too.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import CORE, FILES, Design, statuses

WHY = "covered by the test tb_core"
PK = (
    "package pk;\n  localparam logic Q = 1'b0;\n"
    "  function automatic logic pf();\n    return 1'b0;\n  endfunction\nendpackage\n"
)


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def design(tmp_path: Path, unit: str) -> Design:
    made = Design(tmp_path / "design", {"pk": PK, **FILES, "core": unit + CORE})
    made.filelist.write_bytes(b"+define+E\n" + made.filelist.read_bytes())
    return made


def call(expr: str):
    return lambda vet: vet.module("core").add_assign("floating", expr, waiver=WHY)


@pytest.mark.parametrize("imported", ["import pk::Q;\nimport pk::pf;\n", "import pk::*;\n"])
@pytest.mark.parametrize("expr", ["$unit::Q", "$unit::pf()", "Q"])
def test_a_unit_name_that_a_conditional_import_brings_is_refused(tmp_path, imported, expr):
    made = design(tmp_path, f"`ifdef E\n{imported}`endif\n")
    vet = Vet(Session(made.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        call(expr)(vet)
    message = str(caught.value)
    assert message.startswith("add_assign core"), message
    assert "`ifdef E" in message, message
    assert made.changed(vet) == set()


@pytest.mark.parametrize("expr", ["$unit::Q", "$unit::pf()"])
def test_a_unit_name_that_a_plain_import_brings_is_taken(tmp_path, expr):
    made = design(tmp_path, "import pk::*;\n")
    vet = Vet(Session(made.filelist, top="top"))
    call(expr)(vet)
    assert [(done, status) for done, _, status in statuses(vet)] == [("add_assign", "applied")]


# --- D66, D67, D68 -----------------------------------------------------------------------------------


def unit_design(tmp_path: Path, unit: str, core: str = CORE, extra: dict[str, str] | None = None) -> Design:
    made = Design(tmp_path / "design", {"pk": PK, **(extra or {}), **FILES, "core": unit + core})
    made.filelist.write_bytes(b"+define+E\n" + made.filelist.read_bytes())
    return made


def refused(made: Design, expr: str) -> None:
    vet = Vet(Session(made.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        call(expr)(vet)
    message = str(caught.value)
    assert message.startswith("add_assign core"), message
    assert made.changed(vet) == set()


def taken(made: Design, expr: str) -> None:
    vet = Vet(Session(made.filelist, top="top"))
    call(expr)(vet)
    assert [(done, status) for done, _, status in statuses(vet)] == [("add_assign", "applied")]


def with_module_import(core: str) -> str:
    head, _, rest = core.partition(");\n")
    return head + ");\n  import pk::*;\n" + rest


def test_a_unit_name_is_judged_by_the_imports_of_the_unit_alone(tmp_path):
    made = unit_design(tmp_path, "`ifdef E\nimport pk::*;\n`endif\n", with_module_import(CORE))
    refused(made, "$unit::Q")


def test_the_bare_name_is_taken_through_the_import_of_the_module(tmp_path):
    made = unit_design(tmp_path, "`ifdef E\nimport pk::*;\n`endif\n", with_module_import(CORE))
    taken(made, "Q")


@pytest.mark.parametrize("expr", ["$unit::Q", "Q"])
def test_an_import_that_a_macro_with_a_directive_makes_is_refused(tmp_path, expr):
    unit = "`define IMP \\\n`ifdef E \\\nimport pk::*; \\\n`endif\n`IMP\n"
    refused(unit_design(tmp_path, unit), expr)


PK2 = "package pk2;\n  import pk::*;\n  export pk::*;\n  localparam logic Q2 = Q;\nendpackage\n"


@pytest.mark.parametrize("expr", ["$unit::Q", "Q"])
def test_an_import_that_gives_the_name_through_an_export_is_refused(tmp_path, expr):
    refused(unit_design(tmp_path, "`ifdef E\nimport pk2::*;\n`endif\n", extra={"pk2": PK2}), expr)


@pytest.mark.parametrize("expr", ["$unit::Q", "Q"])
def test_a_plain_import_through_an_export_is_taken(tmp_path, expr):
    taken(unit_design(tmp_path, "import pk2::*;\n", extra={"pk2": PK2}), expr)


PN = "package pn;\n  import pk::*;\n  localparam logic QN = Q;\nendpackage\n"
PC = "package pc;\n`ifdef E\n  import pk::*;\n  export pk::*;\n`endif\n  localparam logic QP = 1'b0;\nendpackage\n"
PCE = "package pce;\n  import pk::*;\n  localparam logic QQ = Q;\n`ifdef E\n  export pk::*;\n`endif\nendpackage\n"


@pytest.mark.parametrize("expr", ["$unit::Q", "Q"])
def test_a_package_that_imports_without_export_does_not_make_the_name_plain(tmp_path, expr):
    made = unit_design(tmp_path, "import pn::*;\n`ifdef E\nimport pk::*;\n`endif\n", extra={"pn": PN})
    refused(made, expr)


@pytest.mark.parametrize("package", ["pc", "pce"])
@pytest.mark.parametrize("expr", ["$unit::Q", "Q"])
def test_an_import_or_export_inside_a_package_counts_with_its_directive(tmp_path, package, expr):
    made = unit_design(tmp_path, f"import {package}::*;\n", extra={package: {"pc": PC, "pce": PCE}[package]})
    refused(made, expr)


PX = "package px;\n  import pk2::*;\n  export pk::*;\n  localparam logic QX = Q;\nendpackage\n"
PXQ = "package px;\n  import pk2::Q;\n  export pk::Q;\nendpackage\n"


@pytest.mark.parametrize("px", [PX, PXQ])
@pytest.mark.parametrize("expr", ["$unit::Q", "Q"])
def test_an_export_of_the_declaring_package_after_an_import_on_the_way_counts(tmp_path, px, expr):
    made = unit_design(tmp_path, "`ifdef E\nimport px::*;\n`endif\n", extra={"pk2": PK2, "px": px})
    refused(made, expr)


PU = "package pu;\n  import pk::*;\n  export pk::*;\nendpackage\n"
PUS = "package pu;\n  import pk::*;\n  export *::*;\nendpackage\n"


@pytest.mark.parametrize("pu", [PU, PUS])
@pytest.mark.parametrize("expr", ["$unit::Q", "Q"])
def test_a_chain_never_makes_a_name_plain(tmp_path, pu, expr):
    made = unit_design(tmp_path, "import pu::*;\n`ifdef E\nimport pk::*;\n`endif\n", extra={"pu": pu})
    refused(made, expr)
