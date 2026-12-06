"""A call in a text that reaches a field of one configuration (issue #178, after the sixth review).

The sixth review of #178 found texts of every configuration that a logic call refused. The owner chose
to fix two of them: a function called by a path from above, and a built-in method on an array of
structs. The others stay stated limits (test_conditional_field_review.py).

RULES

D59 A called last step behind a value is a method of the type of that value, not a field: `sq.size()`
    on a queue of structs, `ua.size()` on an array of structs, `st.len()` on a string. The path check
    of D16 took `size` for a field that it could not find and refused the text. The steps before the
    method still count: `us.qa.size()` is refused when only one configuration declares the field `qa`.
D60 A dotted path that is called goes to the compiler as the whole call (`top.u_core.fx()`), not as the
    bare path, which names no value and could not be bound. The called subroutine is judged by the
    place of its own declaration, and so is each step of its path (rule D58): `top.u_core.fy()` is
    refused when only one configuration declares `fy`. A field of the result counts as before:
    `top.u_core.fs().b` is refused.
D61 (planner, on the first build) D59 holds only for a value whose type has built-in methods and no
    members of its own: an unpacked array (fixed, dynamic, queue, associative), a string, an enum.
    A call behind any other value is followed as before. The first build took `vif.fy()` through a
    virtual interface, where only one configuration declares `fy`; `main` refuses it.
D62 (review) The value of D61 is the step before the method as it is written, with no select. A
    select reaches an element, whose type D61 does not judge: `vifs[0].fy()` on an array of virtual
    interfaces is followed as before, and so refused. `vifs.size()` is taken.

STATED LIMITS

- A method on a value whose meaning depends on a declaration of one configuration is taken, as
  `main` takes it: `cev.num()` for an enum with a member of one configuration, `top.u_core.fs() == '0`
  where `fs` returns a struct with a field of one configuration. These are of the family of the
  stated limit "depends on the size of a struct" (test_conditional_field_review.py).
- A select before a method refuses the method, also a valid one: `aa[0].size()` on an array of
  arrays.
- D59 does not ask whether the type has the method. `vifs.fy()` on an array of virtual interfaces
  and `sq.nosuch()` are taken by the operation; the text is wrong in every configuration, and the
  sign-off reports the new error. A test pins that.
- Older, found by the review, not made by this change: a function of one configuration in the
  compilation unit (`ufe()`, `$unit::ufe()`) was taken; issue #195 refuses it
  (test_conditional_unit_calls.py). A method with a `with` clause that reads
  `item.a` is refused. A `let` called by a path from above is refused.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import CORE, FILES, Design, statuses

WHY = "covered by the test tb_core"
FLOATING = "  logic       floating;\n"
SPKG = (
    "package spkg;\n"
    "  typedef struct packed {\n    logic a;\n`ifdef E\n    logic b;\n`endif\n  } s_t;\n"
    "  typedef struct packed {\n    logic a;\n    logic c;\n  } k_t;\n"
    "endpackage\n"
)
EXTRA = (
    "  typedef struct {\n    logic a;\n`ifdef E\n    logic qa [2];\n`endif\n  } us_t;\n"
    "  typedef enum logic [1:0] {E0, E1} e_t;\n"
    "  spkg::k_t sq [$];\n  spkg::s_t ua [2];\n  string st;\n  us_t us;\n  e_t ev;\n"
    "  function automatic logic fx();\n    return 1'b0;\n  endfunction\n"
    "`ifdef E\n  function automatic logic fy();\n    return 1'b0;\n  endfunction\n`endif\n"
    "  function automatic spkg::s_t fs();\n    return '0;\n  endfunction\n"
)


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def design(tmp_path: Path) -> Design:
    core = CORE.replace(FLOATING, FLOATING + EXTRA)
    made = Design(tmp_path / "design", {"spkg": SPKG, **FILES, "core": core})
    made.filelist.write_bytes(b"+define+E\n" + made.filelist.read_bytes())
    return made


def assign(expr: str):
    return lambda vet: vet.module("core").add_assign("floating", expr, waiver=WHY)


def refused(made: Design, expr: str) -> str:
    vet = Vet(Session(made.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        assign(expr)(vet)
    message = str(caught.value)
    assert message.startswith("add_assign core"), message
    assert "configuration" in message, message
    assert made.changed(vet) == set()
    return message


def taken(made: Design, expr: str) -> None:
    vet = Vet(Session(made.filelist, top="top"))
    assign(expr)(vet)
    assert [(done, status) for done, _, status in statuses(vet)] == [("add_assign", "applied")]


# --- D59 --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "expr",
    ["sq.size() == 0", "ua.size() == 2", "st.len() == 0", "ev.num() == 2", "top.u_core.sq.size() == 0"],
)
def test_a_built_in_method_of_a_value_is_taken(tmp_path, expr):
    """The review saw `sq.size()` refused: `size` was taken for a field of `spkg::k_t`."""
    taken(design(tmp_path), expr)


def test_a_method_behind_a_field_of_one_configuration_is_refused(tmp_path):
    assert "`ifdef E" in refused(design(tmp_path), "us.qa.size() == 2")


def test_a_field_of_one_configuration_beside_a_method_is_refused(tmp_path):
    assert "`ifdef E" in refused(design(tmp_path), "ua.size() == 2 && ua[0].b")


# --- D60 --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("expr", ["top.u_core.fx()", "u_core.fx()", "top.u_core.fs().a", "$root.top.u_core.fx()"])
def test_a_function_of_every_configuration_called_by_a_path_from_above_is_taken(tmp_path, expr):
    """The review saw `top.u_core.fx()` refused: the probe was given the bare path `top.u_core.fx`."""
    taken(design(tmp_path), expr)


@pytest.mark.parametrize("expr", ["top.u_core.fy()", "u_core.fy()", "$root.top.u_core.fy()", "fy()"])
def test_a_function_of_one_configuration_is_refused(tmp_path, expr):
    assert "`ifdef E" in refused(design(tmp_path), expr)


def test_a_field_of_one_configuration_of_the_result_of_such_a_call_is_refused(tmp_path):
    assert "`ifdef E" in refused(design(tmp_path), "top.u_core.fs().b")


# --- D61 --------------------------------------------------------------------------------------------

IFC = (
    "interface ifc;\n  logic l;\n"
    "`ifdef E\n  function automatic logic fy();\n    return 1'b0;\n  endfunction\n`endif\nendinterface\n"
)
VIF = "  ifc i_c ();\n  virtual ifc vif = i_c;\n"


def test_a_function_of_one_configuration_behind_a_virtual_interface_is_refused(tmp_path):
    core = CORE.replace(FLOATING, FLOATING + EXTRA + VIF)
    made = Design(tmp_path / "design", {"spkg": SPKG, "ifc": IFC, **FILES, "core": core})
    made.filelist.write_bytes(b"+define+E\n" + made.filelist.read_bytes())
    refused(made, "vif.fy()")


# --- D62 --------------------------------------------------------------------------------------------

VIFS = "  ifc i_c ();\n  virtual ifc vifs [2];\n  virtual ifc vq [$];\n"


def vif_design(tmp_path: Path) -> Design:
    core = CORE.replace(FLOATING, FLOATING + EXTRA + VIFS)
    made = Design(tmp_path / "design", {"spkg": SPKG, "ifc": IFC, **FILES, "core": core})
    made.filelist.write_bytes(b"+define+E\n" + made.filelist.read_bytes())
    return made


@pytest.mark.parametrize("expr", ["vifs[0].fy()", "vifs[1].fy() == 1'b0", "vq[0].fy()"])
def test_a_function_of_one_configuration_behind_an_element_of_virtual_interfaces_is_refused(tmp_path, expr):
    """The review saw each taken: D61 judged the type of the array, not of its element."""
    refused(vif_design(tmp_path), expr)


def test_a_built_in_method_of_an_array_of_virtual_interfaces_is_taken(tmp_path):
    taken(vif_design(tmp_path), "vifs.size() == 2")


CEV = "  typedef enum logic [1:0] {C0,\n`ifdef E\n    C1,\n`endif\n    C2} ce_t;\n  ce_t cev;\n  logic aa [2][2];\n"


def test_a_method_of_an_enum_with_a_member_of_one_configuration_is_taken(tmp_path):
    """Stated limit: no name in `cev.num()` stands inside a directive; the count of members does."""
    core = CORE.replace(FLOATING, FLOATING + EXTRA + CEV)
    made = Design(tmp_path / "design", {"spkg": SPKG, **FILES, "core": core})
    made.filelist.write_bytes(b"+define+E\n" + made.filelist.read_bytes())
    taken(made, "cev.num() == 3")


def test_a_method_behind_a_select_is_refused(tmp_path):
    """Stated limit (D62): `aa[0].size()` is valid in every configuration and refused all the same."""
    core = CORE.replace(FLOATING, FLOATING + EXTRA + CEV)
    made = Design(tmp_path / "design", {"spkg": SPKG, **FILES, "core": core})
    made.filelist.write_bytes(b"+define+E\n" + made.filelist.read_bytes())
    vet = Vet(Session(made.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        assign("aa[0].size() == 2")(vet)
    assert str(caught.value).startswith("add_assign core"), caught.value


@pytest.mark.parametrize("expr", ["vifs.fy()", "sq.nosuch() == 0"])
def test_a_method_that_the_array_does_not_have_fails_at_the_sign_off(tmp_path, expr):
    """Stated limit: D59 does not ask whether the type has the method. The text is wrong in every
    configuration, so the operation takes it and the sign-off reports the new error."""
    made = vif_design(tmp_path)
    vet = Vet(Session(made.filelist, top="top"))
    assign(expr)(vet)
    result = vet.finish()
    assert not result.ok, result.report()
