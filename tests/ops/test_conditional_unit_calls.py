"""A call of a function that the compilation unit declares in one configuration (issue #195).

A function can stand at file level, outside every module, in the compilation unit (`$unit`). When only
one configuration declares it (inside `` `ifdef E ``), a logic call that names it compiles in that
configuration and not in the other. The review of #178 saw `add_assign("floating", "ufe()")` and
`add_assign("floating", "$unit::ufe()")` applied.

OWNER DECISION (2026-12-05)

- Such a call is refused, as rule D60 refuses a function of one configuration in the module. The
  decision comes from the elaborated design. The message starts with `<op> <module>: `.
- The enum with a member of one configuration (`cev.num()`) stays a stated limit. The chapter on limits
  says so under "A text that depends on the size of a struct", and
  test_conditional_field_calls.py pins it.

RULES

D63 A call of a function that the compilation unit declares inside a conditional directive is refused,
    written as a bare name (`ufe()`) or with `$unit::` (`$unit::ufe()`). The message names the
    directive. It holds for every logic operation that takes a text; `add_assign` and `connect` are
    tested. (`replace_expr` refuses every call of a function, as the chapter on limits says.)
D64 A function of the compilation unit that every configuration declares is taken, in both forms.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import CORE, FILES, Design, statuses

WHY = "covered by the test tb_core"
UNIT = (
    "function automatic logic uf();\n  return 1'b0;\nendfunction\n"
    "`ifdef E\nfunction automatic logic ufe();\n  return 1'b0;\nendfunction\n`endif\n"
)


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def design(tmp_path: Path) -> Design:
    made = Design(tmp_path / "design", {**FILES, "core": UNIT + CORE})
    made.filelist.write_bytes(b"+define+E\n" + made.filelist.read_bytes())
    return made


OPS = {
    "add_assign": lambda expr: lambda vet: vet.module("core").add_assign("floating", expr, waiver=WHY),
    "connect": lambda expr: (
        lambda vet: vet.module("core").instance("u_timer").connect("en_i", expr, was="en_i[0]", waiver=WHY)
    ),
}


# --- D63 --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("op", OPS)
@pytest.mark.parametrize("expr", ["ufe()", "$unit::ufe()", "ufe() | 1'b0"])
def test_a_function_of_one_configuration_in_the_compilation_unit_is_refused(tmp_path, op, expr):
    made = design(tmp_path)
    vet = Vet(Session(made.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        OPS[op](expr)(vet)
    message = str(caught.value)
    assert message.startswith(f"{op} core"), message
    assert "configuration" in message, message
    assert "`ifdef E" in message, message
    assert made.changed(vet) == set()


# --- D64 --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("op", OPS)
@pytest.mark.parametrize("expr", ["uf()", "$unit::uf()"])
def test_a_function_of_every_configuration_in_the_compilation_unit_is_taken(tmp_path, op, expr):
    made = design(tmp_path)
    vet = Vet(Session(made.filelist, top="top"))
    OPS[op](expr)(vet)
    assert [(done, status) for done, _, status in statuses(vet)] == [(op, "applied")]
