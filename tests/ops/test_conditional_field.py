"""A field of a struct of one configuration, reached through an expression (issue #178, second half).

Rule D16 looks at a field at the end of a path of names (`s.b`, `s[0].b`). A field that an
expression reaches another way was not looked at: through parentheses, a call, a cast, a
conditional expression, a constant of a package, or as the key of an assignment pattern. When
only one branch of a conditional directive declares the field, the edit is right for the loaded
configuration, the other one fails with `UnknownMember`, and the sign-off says ok.

Owner decision of 2026-12-03: take the type of the sub-expression as the compiler binds it and
check the field there. When a member access cannot be typed, refuse the call. Some valid calls
are then refused, and that is accepted.

HOW THE COMPILER IS ASKED, measured with pyslang 12.1.0

The binding has no call that binds the text of an expression in a scope. The compiler does bind
the connection of a port of a `bind` instance in the scope of its target. So the adapter makes a
second compilation from the same syntax trees and one more tree, with a module that has one port
and a `bind` of it into the module of the call, with the expression as the connection. The bound
expression gives each member access with the field that the compiler found.

RULES

D36 Every field that the expression reads counts, however the expression reaches the struct:
    `(s).b`, `spkg::f(x).b`, `spkg::PS.b`, `spkg::s_t'(v).b`, `(c ? s : t).b`, and a field inside
    a larger expression. A field that a conditional directive declares is refused with the
    message of rule D11. The place test is that of D11 to D14.
D37 An assignment pattern with names as keys writes every field of its struct. It is refused
    when one field of that struct stands inside a conditional directive.
D38 A field that every configuration declares is taken, reached in each of these ways.
D39 When the compiler cannot bind the expression in the module, the call is refused: the message
    starts with the operation and the module and says that the field cannot be typed. A name
    that only a wildcard import brings, and that the module does not use yet, is such a case:
    a `bind` does not import it.
D40 The second compilation is made only for an expression that needs it: one with a member
    access whose left side is more than names and selects, a member access behind a name of a
    package, or an assignment pattern with names as keys. Any other expression costs what it
    cost before. The adapter method is `Design.reached_fields`.
D41 The rule holds for each argument that rule D11 looks at, not only for `add_assign`.

STATED LIMITS

- D39 refuses valid calls. The script can write the edit as a raw splice.
- D37 refuses a pattern for a struct with a conditional field also when the pattern names only
  fields that every configuration has and a `default`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from hdl_vet.slang_adapter import Design as Loaded
from override_design import CORE, FILES, Design, statuses

WHY = "covered by the test tb_core"
FLOATING = "  logic       floating;\n"
SPKG = (
    "package spkg;\n"
    "  typedef struct packed {\n    logic a;\n`ifdef E\n    logic b;\n`endif\n  } s_t;\n"
    "  typedef struct packed {\n    logic a;\n    logic c;\n  } k_t;\n"
    "  localparam s_t PS = '0;\n"
    "  localparam k_t PK = '0;\n"
    "  function automatic s_t f(input logic x);\n    return '0;\n  endfunction\n"
    "  function automatic k_t g(input logic x);\n    return '0;\n  endfunction\n"
    "endpackage\n"
)
VARS = "  spkg::s_t s;\n  spkg::s_t t;\n  spkg::k_t k;\n  assign s = '0;\n  assign t = '0;\n  assign k = '0;\n"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def design(tmp_path: Path, extra: str = "") -> Design:
    core = CORE.replace(FLOATING, FLOATING + extra + VARS)
    made = Design(tmp_path / "design", {"spkg": SPKG, **FILES, "core": core})
    made.filelist.write_bytes(b"+define+E\n" + made.filelist.read_bytes())
    return made


def assign(expr: str):
    return lambda vet: vet.module("core").add_assign("floating", expr, waiver=WHY)


def refused(made: Design, call, op: str = "add_assign") -> str:
    vet = Vet(Session(made.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        call(vet)
    message = str(caught.value)
    assert message.startswith(f"{op} core"), message
    assert made.changed(vet) == set()
    assert statuses(vet) == []
    return message


def taken(made: Design, call, op: str = "add_assign") -> None:
    vet = Vet(Session(made.filelist, top="top"))
    call(vet)
    assert [(done, status) for done, _, status in statuses(vet)] == [(op, "applied")]


# --- D36 --------------------------------------------------------------------------------------------

REACHED = [
    "(s).b",
    "spkg::f(en_i[0]).b",
    "spkg::PS.b",
    "spkg::s_t'(en_i).b",
    "(en_i[0] ? s : t).b",
    "en_i[1] & (s).b",
    "{1'b0, (s).b} == 2'b01",
    "spkg::f((t).b).a",
    "((s)).b",
]


@pytest.mark.parametrize("expr", REACHED)
def test_a_field_of_one_configuration_is_refused_however_it_is_reached(tmp_path, expr):
    message = refused(design(tmp_path), assign(expr))
    assert "'b'" in message and "`ifdef E" in message and "configuration" in message, message


# --- D37 --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("expr", ["spkg::s_t'{a: 1'b0, b: 1'b1}", "s == spkg::s_t'{a: en_i[0], b: en_i[1]}"])
def test_a_pattern_that_writes_a_field_of_one_configuration_is_refused(tmp_path, expr):
    message = refused(design(tmp_path), assign(expr))
    assert "`ifdef E" in message and "configuration" in message, message


# --- D38 --------------------------------------------------------------------------------------------

EVERY = [
    "(k).c",
    "spkg::g(en_i[0]).c",
    "spkg::PK.c",
    "spkg::k_t'(en_i).c",
    "(en_i[0] ? k : spkg::PK).a",
    "(s).a",
    "spkg::f(en_i[0]).a",
    "spkg::PS.a",
    "k == spkg::k_t'{a: 1'b0, c: 1'b1}",
    "(en_i[0])",
]


@pytest.mark.parametrize("expr", EVERY)
def test_a_field_of_every_configuration_is_taken(tmp_path, expr):
    taken(design(tmp_path), assign(expr))


# --- D39 --------------------------------------------------------------------------------------------


def test_an_expression_that_the_compiler_cannot_bind_is_refused(tmp_path):
    """`g` comes through the wildcard import only, and the module does not use it yet."""
    message = refused(design(tmp_path, "  import spkg::*;\n"), assign("g(en_i[0]).c"))
    assert "cannot be typed" in message, message


def test_the_same_expression_with_the_package_named_is_taken(tmp_path):
    taken(design(tmp_path, "  import spkg::*;\n"), assign("spkg::g(en_i[0]).c"))


# --- D40 --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("expr", ["en_i[0] & en_i[1]", "s.a", "k.c | spkg::PK", "cnt[3:0] == 4'd2"])
def test_an_expression_without_such_a_member_access_makes_no_second_compilation(tmp_path, monkeypatch, expr):
    def never(self, *args, **kwargs):
        raise AssertionError("a second compilation was made")

    monkeypatch.setattr(Loaded, "reached_fields", never, raising=False)
    taken(design(tmp_path), assign(expr))


def test_a_path_of_names_is_refused_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(
        Loaded, "reached_fields", lambda self, *a, **k: pytest.fail("not needed for `s.b`"), raising=False
    )
    message = refused(design(tmp_path), assign("s.b"))
    assert "`ifdef E" in message, message


# --- D41 --------------------------------------------------------------------------------------------

OTHER = {
    "connect": lambda vet: vet.module("core").instance("u_timer").connect("en_i", "(s).b", was="en_i[0]", waiver=WHY),
    "add_wire": lambda vet: vet.module("core").add_wire("nw", width="$bits(spkg::PS.b)"),
}


@pytest.mark.parametrize("op", sorted(OTHER))
def test_the_rule_holds_for_the_other_arguments(tmp_path, op):
    made = design(tmp_path)
    vet = Vet(Session(made.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        OTHER[op](vet)
    message = str(caught.value)
    assert message.startswith(op), message
    assert "`ifdef E" in message and "configuration" in message, message
    assert made.changed(vet) == set()
