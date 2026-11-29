"""Stated limits of the calls that had no test (#106, the second batch).

The survey of 2026-11-27 listed the claims of the chapter on limits that no test asserts. This file
takes seven from the items "Arguments that are checked late or not at all", "Paths after a
replacement" and the list of what the tool does not edit. Each test shows that the limit is still
a limit. A test that fails means that the limit is gone or is stated wrongly, and the chapter has
to change with it.

T1  An argument whose `repr` or `str` raises gives that Python error, and no `VetError`. (The
    chapter also names an iteration that raises. That is not tested here.)
T2  A type that is a text is not parsed at the call. `logic x1; logic` for `add_wire` is taken,
    and the sign-off fails.
T3  A value that is a text is not parsed at the call. `8;` for `set_param` is taken, and the
    sign-off fails.
T4  The kind of `Vet.expect` and of `Vet.permit` is not compared with the kinds that exist: a
    kind that is spelled wrong is taken. For `expect` the sign-off then says that it did not
    see the change. For `permit` nothing says so.
T5  An instance with a positional parameter override is not edited: `set_param` refuses it.
T6  After `replace_module`, `punch_port` through that instance is refused (#149). It walked the
    design of the start of the run and edited the old module, until
    tests/ops/test_replaced_path.py.
T7  A name that text disabled by a conditional directive only reads is refused as a new name,
    as a name that it declares is: every identifier of the disabled text counts.

The third batch (2026-11-29):

T8   An argument whose iteration raises gives that Python error, and no `VetError`: the scripts
     of `Vet.finish`.
T9   `Vet.restore` raises `SessionError`, which is no `VetError`, for a file that is not there
     and for a path that cannot be read as a file (a folder).
T10  `Vet.propagate_param` takes a path through an instance with an escaped name in the spelling
     of the design, a backslash before the name and a blank after it. The spelling without them
     is refused, and nothing is edited.
T11  `Vet.expect` and `Vet.permit` take that spelling too, and the expectation is met. They do
     not refuse the other spelling: a path is a pattern for them. Such an expectation matches
     nothing, and the sign-off says that it did not see the change. The chapter said until now
     that all four calls refuse it.
T12  The name of a macro that disabled text defines counts as a name of that text, and so do the
     names of its arguments: `add_wire` refuses them. Another name is taken.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session, SessionError

LEAF = (
    "module {name} #(parameter int N = 1, parameter type T = logic) (input logic a, output logic y);\n"
    "  assign y = a;\nendmodule\n"
)
TOP = "module top (input logic a, output logic y);\n  leaf u (.a(a), .y(y));\nendmodule\n"
WHY = "the reviewer looked at it"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def build(tmp_path: Path, top_text: str = TOP) -> Vet:
    root = tmp_path / "design"
    (root / "rtl").mkdir(parents=True)
    files = {"leaf.sv": LEAF.format(name="leaf"), "leaf3.sv": LEAF.format(name="leaf3"), "top.sv": top_text}
    for name, text in files.items():
        (root / "rtl" / name).write_bytes(text.encode())
    (root / "design.f").write_bytes("".join(f"rtl/{name}\n" for name in files).encode())
    return Vet(Session(root / "design.f", top="top"))


@pytest.fixture
def vet(tmp_path: Path) -> Vet:
    return build(tmp_path)


class Bad:
    def __repr__(self) -> str:
        raise RuntimeError("repr raises")

    __str__ = __repr__


def test_an_argument_whose_repr_raises_gives_that_error(vet):
    with pytest.raises(RuntimeError, match="repr raises") as caught:
        vet.module("leaf").add_wire("w3", Bad())
    assert not isinstance(caught.value, VetError)


def test_a_type_text_is_caught_only_at_the_sign_off(vet):
    vet.module("leaf").add_wire("w4", None, type="logic x1; logic")
    assert [(r.op, r.status) for r in vet.log] == [("add_wire", "applied")]
    result = vet.finish()
    assert not result.ok
    assert "add_wire leaf w4" in result.report(), result.report()


def test_a_value_text_is_caught_only_at_the_sign_off(vet):
    vet.module("top").instance("u").set_param("N", "8;", waiver=WHY)
    assert [(r.op, r.status) for r in vet.log] == [("set_param", "applied")]
    result = vet.finish()
    assert not result.ok
    assert "new diagnostic" in result.report(), result.report()


@pytest.mark.parametrize("call", ["expect", "permit"])
def test_a_kind_that_is_spelled_wrong_is_taken(vet, call):
    getattr(vet, call)("prot-added", "top", "x")
    result = vet.finish()
    assert result.ok == (call == "permit"), result.report()
    if call == "expect":
        assert "expected change not seen: prot-added" in result.report(), result.report()


def test_a_positional_parameter_override_is_not_edited(tmp_path):
    vet = build(tmp_path, TOP.replace("leaf u", "leaf #(2) u"))
    with pytest.raises(VetError) as caught:
        vet.module("top").instance("u").set_param("N", 3, waiver=WHY)
    message = str(caught.value)
    assert message.startswith("set_param top.u: "), message
    assert "positional" in message, message
    assert list(vet.log) == []


def test_a_punch_after_a_replacement_is_refused(vet):
    vet.module("top").instance("u").replace_module("leaf3", waiver=WHY)
    with pytest.raises(VetError, match="replace_module"):
        vet.punch_port("pin", "input", "top.u")
    assert "add_port" not in [r.op for r in vet.log]


DISABLED = (
    "module top (input logic a, output logic y);\n"
    "`ifdef OTHER_CONFIG\n  logic declared;\n  assign y = only_read;\n`endif\n"
    "  leaf u (.a(a), .y(y));\nendmodule\n"
)


@pytest.mark.parametrize("name", ["declared", "only_read"])
def test_a_name_of_disabled_text_is_refused_as_a_new_name(tmp_path, name):
    vet = build(tmp_path, DISABLED)
    with pytest.raises(VetError) as caught:
        vet.module("top").add_wire(name)
    message = str(caught.value)
    assert message.startswith("add_wire top: "), message
    assert name in message and "disabled by" in message, message
    assert list(vet.log) == []


# --- the third batch (#106): T8 to T11 ---------------------------------------------------------------


class Loop:
    def __iter__(self):
        raise RuntimeError("iteration raises")


def test_an_argument_whose_iteration_raises_gives_that_error(vet):
    with pytest.raises(RuntimeError, match="iteration raises") as caught:
        vet.finish(Loop())
    assert not isinstance(caught.value, VetError)


@pytest.mark.parametrize("name", ["none.hdlvet", "folder"])
def test_restore_of_a_file_that_is_not_there_is_a_session_error(tmp_path, name):
    (tmp_path / "folder").mkdir()
    with pytest.raises(SessionError, match=name) as caught:
        Vet.restore(tmp_path / name)
    assert not isinstance(caught.value, VetError)


ESC_LEAF = "module leaf #(parameter int N = 1) (input logic d, output logic q);\n  assign q = d;\nendmodule\n"
ESC_MID = "module mid (input logic d, output logic q);\n  leaf \\u/esc (.d(d), .q(q));\nendmodule\n"
ESC_TOP = "module top (input logic d, output logic q);\n  mid u_mid (.d(d), .q(q));\nendmodule\n"
AS_PRINTED = "top.u_mid.\\u/esc "
BARE = "top.u_mid.u/esc"


@pytest.fixture
def escaped(tmp_path: Path) -> Vet:
    root = tmp_path / "escaped"
    (root / "rtl").mkdir(parents=True)
    files = {"leaf.sv": ESC_LEAF, "mid.sv": ESC_MID, "top.sv": ESC_TOP}
    for name, text in files.items():
        (root / "rtl" / name).write_bytes(text.encode())
    (root / "design.f").write_bytes("".join(f"rtl/{name}\n" for name in files).encode())
    return Vet(Session(root / "design.f", top="top"))


def test_propagate_param_takes_an_escaped_name_as_the_design_prints_it(escaped):
    escaped.propagate_param("N", AS_PRINTED)
    result = escaped.finish()
    assert result.ok, result.report()
    assert ("param-changed", "top.u_mid") in {(c.kind, c.path) for c in result.changes}


def test_propagate_param_refuses_the_spelling_without_the_backslash(escaped):
    with pytest.raises(VetError) as caught:
        escaped.propagate_param("N", BARE)
    assert str(caught.value).startswith("propagate_param"), caught.value
    assert list(escaped.log) == []


@pytest.mark.parametrize("call", ["expect", "permit"])
def test_an_expectation_takes_an_escaped_name_as_the_design_prints_it(escaped, call):
    escaped.punch_port("dft_en", "input", AS_PRINTED)
    getattr(escaped, call)("port-added", AS_PRINTED, "dft_en")
    result = escaped.finish()
    assert result.ok, result.report()


def test_an_expectation_in_the_other_spelling_is_taken_and_matches_nothing(escaped):
    escaped.punch_port("dft_en", "input", AS_PRINTED)
    escaped.expect("port-added", BARE, "dft_en")
    result = escaped.finish()
    assert not result.ok
    assert "expected change not seen: port-added" in result.report(), result.report()


# --- T12: a macro that disabled text defines ------------------------------------------------------

DEFINES = (
    "module top (input logic a, output logic y);\n"
    "`ifdef OTHER_CONFIG\n`define MAC(arg_a) (arg_a)\n`endif\n"
    "  leaf u (.a(a), .y(y));\nendmodule\n"
)


@pytest.mark.parametrize("name", ["MAC", "arg_a"])
def test_the_name_of_a_macro_that_disabled_text_defines_is_refused_as_a_new_name(tmp_path, name):
    vet = build(tmp_path, DEFINES)
    with pytest.raises(VetError) as caught:
        vet.module("top").add_wire(name)
    message = str(caught.value)
    assert message.startswith("add_wire top: "), message
    assert name in message and "disabled by" in message, message
    assert list(vet.log) == []


def test_another_name_is_taken_in_that_module(tmp_path):
    vet = build(tmp_path, DEFINES)
    vet.module("top").add_wire("fresh")
    assert [(r.op, r.status) for r in vet.log] == [("add_wire", "applied")]
