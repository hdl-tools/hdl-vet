"""Stated limits of the chapter on limits that had no test (#106, stage 6).

Each test shows that a limit of the chapter is still a limit. A test that fails means that the
limit is gone or is stated wrongly, and the chapter has to change with it. Measured on 2026-12-05,
without Yosys.

L8  Operations that cancel each other. `punch_port` undone with `remove_port` in each module: the
    port records are "cancelled", and the `connect` records stay "applied". A replacement that
    goes back with another parameter value and then there again: the first two records are
    "cancelled", with no look at the design between them. `set_param` and `connect` back to the
    first value stay "applied". A raw splice that writes a removed wire again after the pair
    leaves the pair "cancelled", and the sign-off fails.
L9  A file that cannot be read by itself. A comment added to a file that uses a macro of a header
    marks its module: with no Yosys and no waiver it is refused, as a change of logic is. The
    same comment in a file that can be read by itself needs nothing.
L10 An `interface class` in a module makes a raw splice in it outside the modules: refused with
    no waiver, and in `Result.outside` with one. The same splice in a module without it is
    inside.
L11 A type parameter at another type than its default. A harmless raw splice in such a module
    gives the record "error", and the detail names the parameter. The engine is not asked. At
    the default type the engine is asked.
L12 `__LINE__`. The header line that hdl-vet writes into a changed file moves every line down by
    one. A port whose width is `__LINE__` changes, and the sign-off fails on it.
L13 Time. A `connect` that follows an `add_port` loads the design again. After an `add_wire` it
    does not.
L14 Wiring is not compared. `add_assign` with a name, a select with a constant index, a
    concatenation, a replication or a constant needs nothing. A `let` name and a select with an
    enum name as index are logic: with no Yosys and no waiver they are refused.
L15 Not compared. `disconnect`, the removals, `punch_port` and `propagate_param` are applied with
    no Yosys and no waiver, and the result has no record of a comparison.
"""

from __future__ import annotations

import pytest

from hdl_vet import equiv
from hdl_vet.ops import VetError
from override_design import Design, statuses

WHY = "the reviewer looked at it"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def log(vet) -> list[tuple[str, str]]:
    return [(r.op, r.status) for r in vet.log]


# --- L8: operations that cancel each other --------------------------------------------------------

LEAF = "module leaf (input logic a, input logic spare, output logic y);\n  assign y = a;\nendmodule\n"
MID = "module mid (input logic a, input logic b, output logic y);\n  leaf u_l (.a(a), .spare(b), .y(y));\nendmodule\n"
TOP = "module top (input logic a, input logic b, output logic y);\n  mid u_m (.a(a), .b(b), .y(y));\nendmodule\n"
CHILD = "module {name} #(parameter int K = 0) (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
ONE = "module top (input logic a, output logic y);\n  child u0 (.a(a), .y(y));\nendmodule\n"


def children(tmp_path) -> Design:
    return Design(
        tmp_path / "design", {"child": CHILD.format(name="child"), "child2": CHILD.format(name="child2"), "top": ONE}
    )


def test_a_punched_port_that_is_removed_again_keeps_its_connect_records_applied(tmp_path):
    vet = Design(tmp_path / "design", {"leaf": LEAF, "mid": MID, "top": TOP}).vet()
    vet.punch_port("pp", "input", to="top.u_m.u_l")
    for module in ("leaf", "mid", "top"):
        vet.module(module).remove_port("pp")
    result = vet.finish()
    assert result.ok, result.report()
    assert result.files == {}
    assert statuses(vet) == [
        ("add_port", "top", "cancelled"),
        ("add_port", "mid", "cancelled"),
        ("add_port", "leaf", "cancelled"),
        ("connect", "mid.u_l", "applied"),
        ("connect", "top.u_m", "applied"),
        ("remove_port", "leaf", "cancelled"),
        ("remove_port", "mid", "cancelled"),
        ("remove_port", "top", "cancelled"),
    ]


def test_a_replacement_pair_that_more_calls_follow_is_cancelled_without_a_look(tmp_path):
    """The way back leaves K at 1: alone, that pair would stay applied (C3 of tests/ops/test_cancelled.py)."""
    vet = children(tmp_path).vet()
    u0 = vet.module("top").instance("u0")
    u0.replace_module("child2", waiver=WHY)
    u0.replace_module("child", waiver=WHY, set_params={"K": 1})
    u0.replace_module("child2", waiver=WHY)
    result = vet.finish()
    assert result.ok, result.report()
    assert log(vet) == [("replace_module", "cancelled"), ("replace_module", "cancelled"), ("replace_module", "applied")]


def test_set_param_and_connect_back_to_the_first_value_stay_applied(tmp_path):
    vet = children(tmp_path).vet()
    u0 = vet.module("top").instance("u0")
    u0.set_param("K", 1, waiver=WHY)
    u0.set_param("K", 0, was=1, waiver=WHY)
    u0.connect("a", "1'b0", was="a")
    u0.connect("a", "a", was="1'b0")
    vet.finish()
    assert log(vet) == [("set_param", "applied")] * 2 + [("connect", "applied")] * 2


def test_a_raw_splice_after_a_pair_leaves_the_pair_cancelled(tmp_path):
    design = children(tmp_path)
    vet = design.vet()
    top = vet.module("top")
    top.add_wire("w2")
    top.remove_wire("w2")
    design.replace(vet, "top", b"  child u0", b"  logic w2;\n  child u0", waiver=WHY)
    result = vet.finish()
    assert log(vet) == [("add_wire", "cancelled"), ("remove_wire", "cancelled")]
    assert not result.ok
    assert [str(c) for c in result.failed_checks] == [
        "remove_wire top w2: the declaration is still there in the final design"
    ]


# --- L9: a file that cannot be read by itself -----------------------------------------------------

DEFS = b"`define ONE 1'b1\n"
USES = (
    '`include "defs.svh"\n'
    "module top (input logic a, output logic y, output logic z);\n"
    "  plain u (.a(a), .y(z));\n"
    "  assign y = a & `ONE;\n"
    "endmodule\n"
)
PLAIN = "module plain (input logic a, output logic y);\n  assign y = a;\nendmodule\n"


@pytest.fixture
def header(tmp_path) -> Design:
    design = Design(tmp_path / "design", {"plain": PLAIN, "top": USES})
    (design.root / "rtl" / "defs.svh").write_bytes(DEFS)
    return design


def test_a_comment_in_a_file_with_a_macro_of_a_header_marks_the_module(header):
    vet = header.vet()
    assert vet.design.diagnostics() == []
    with pytest.raises(VetError) as caught:
        header.replace(vet, "top", b"  assign y", b"  // a note\n  assign y")
    message = str(caught.value)
    assert message.startswith("splice top.sv: the equivalence check needs Yosys"), message
    header.replace(vet, "top", b"  assign y", b"  // a note\n  assign y", waiver=WHY)
    result = vet.finish()
    assert [(r.module, r.status) for r in result.equivalence] == [("top", "waived")]


def test_the_same_comment_in_a_file_that_can_be_read_by_itself_needs_nothing(header):
    vet = header.vet()
    header.replace(vet, "plain", b"  assign y", b"  // a note\n  assign y")
    result = vet.finish()
    assert result.ok, result.report()
    assert result.equivalence == [] and result.outside == []


# --- L10: an interface class ----------------------------------------------------------------------

CLASS = "module top (input logic a, output logic y);\n  interface class ic;\n  endclass\n  assign y = a;\nendmodule\n"
NO_CLASS = "module top (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
INVERT = (b"assign y = a;", b"assign y = ~a;")


def test_a_splice_in_a_module_with_an_interface_class_is_outside(tmp_path):
    design = Design(tmp_path / "design", {"top": CLASS})
    vet = design.vet()
    assert vet.design.diagnostics() == []
    with pytest.raises(VetError) as caught:
        design.replace(vet, "top", *INVERT)
    message = str(caught.value)
    assert message.startswith("splice top.sv: "), message
    assert "is outside the text of one module" in message, message
    design.replace(vet, "top", *INVERT, waiver=WHY)
    result = vet.finish()
    assert result.equivalence == []
    assert [(o.file, o.waiver) for o in result.outside] == [("rtl/top.sv", WHY)]


def test_the_same_splice_in_a_module_without_one_is_inside(tmp_path):
    design = Design(tmp_path / "design", {"top": NO_CLASS})
    vet = design.vet()
    design.replace(vet, "top", *INVERT, waiver=WHY)
    result = vet.finish()
    assert result.outside == []
    assert [(r.module, r.status) for r in result.equivalence] == [("top", "waived")]


# --- L11: a type parameter at another type than its default ----------------------------------------

TYPED = (
    "module leaf #(parameter type T = logic) (input logic a, output logic q);\n"
    "  T x;\n  assign x = a;\n  assign q = x;\nendmodule\n"
)
WIDE = "module top (input logic a, output logic y);\n  leaf #(.T(logic [1:0])) u (.a(a), .q(y));\nendmodule\n"


@pytest.mark.parametrize("wide", [True, False], ids=["another-type", "default-type"])
def test_a_harmless_splice_beside_a_type_parameter_at_another_type_is_an_error(tmp_path, monkeypatch, wide):
    """Yosys is said to be there, and the engine fails: the record shows whether it was asked."""

    def engine(*args, **kwargs):
        raise RuntimeError("the engine was asked")

    monkeypatch.setattr(equiv, "available", lambda: True)
    monkeypatch.setattr(equiv, "check", engine)
    top = WIDE if wide else WIDE.replace("#(.T(logic [1:0])) ", "")
    design = Design(tmp_path / "design", {"leaf": TYPED, "top": top})
    vet = design.vet()
    design.replace(vet, "leaf", b"assign q = x;", b"assign q = x & 1'b1;")
    result = vet.finish()
    (record,) = result.equivalence
    assert (record.module, record.status) == ("leaf", "error")
    assert not result.ok
    if wide:
        assert record.detail == (
            "the type parameter T is set to the type logic[1:0], not to its default: the check does not cover it"
        )
    else:
        assert "the engine was asked" in record.detail, record.detail


# --- L12: __LINE__ --------------------------------------------------------------------------------

LINE = "module top (\n  input logic a,\n  output logic [`__LINE__:0] y\n);\n  assign y = {$bits(y){a}};\nendmodule\n"


def test_the_header_line_moves_line_and_the_sign_off_sees_the_port_change(tmp_path):
    vet = Design(tmp_path / "design", {"top": LINE}).vet()
    assert vet.design.diagnostics() == []
    vet.module("top").add_wire("w2")
    result = vet.finish()
    assert not result.ok
    assert result.report().splitlines()[1:] == ["  unexpected change: port-changed top y: 'output 4' -> 'output 5'"]
    (text,) = result.files.values()
    assert text.startswith(b"// Modified by hdl-vet\n")


# --- L13: time ------------------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["add_port", "add_wire"])
def test_a_connect_after_an_add_port_loads_the_design_again(tmp_path, first):
    vet = children(tmp_path).vet()
    getattr(vet.module("child"), first)("q", *(["input"] if first == "add_port" else []))
    assert vet.session.reloads == 0
    vet.module("top").instance("u0").connect("a", "1'b0", was="a")
    assert vet.session.reloads == (1 if first == "add_port" else 0)


# --- L14: wiring is not compared ------------------------------------------------------------------

PKG = "package pk;\n  typedef enum logic [1:0] { E0, E1 } e_t;\nendpackage\n"
WIRED = (
    "module top (input logic a, input logic [3:0] b, output logic [1:0] z);\n"
    "  import pk::*;\n"
    "  let one = 1'b1;\n"
    "endmodule\n"
)


@pytest.fixture
def wired(tmp_path) -> Design:
    return Design(tmp_path / "design", {"pk": PKG, "top": WIRED})


@pytest.mark.parametrize("expr", ["b[1:0]", "{b[1], a}", "{a, a}", "{2{a}}", "2'b01"])
def test_add_assign_with_wiring_needs_nothing(wired, expr):
    vet = wired.vet()
    vet.module("top").add_assign("z", expr)
    result = vet.finish()
    assert result.ok, result.report()
    assert result.equivalence == []


@pytest.mark.parametrize("expr", ["{one, one}", "{b[E1], a}"], ids=["let-name", "enum-index"])
def test_a_let_name_and_an_enum_index_cost_a_proof_or_a_waiver(wired, expr):
    vet = wired.vet()
    with pytest.raises(VetError) as caught:
        vet.module("top").add_assign("z", expr)
    message = str(caught.value)
    assert message.startswith("add_assign top: the equivalence check needs Yosys"), message
    assert list(vet.log) == []


# --- L15: not compared ----------------------------------------------------------------------------

N_LEAF = (
    "module leaf #(parameter int W = 1)\n"
    "  (input logic a, input logic s, input logic t, output logic y, output logic u);\n"
    "  logic n;\n  logic m;\n  assign n = a;\n  assign m = s;\n  assign y = n;\n  assign u = s;\nendmodule\n"
)
N_MID = (
    "module mid (input logic a, input logic s, output logic y);\n  logic un;\n"
    "  leaf u_l (.a(a), .s(s), .t(s), .y(y), .u(un));\n  leaf u_x (.a(a), .s(s), .t(s), .y(), .u());\nendmodule\n"
)
N_TOP = "module top (input logic a, input logic s, output logic y);\n  mid u_m (.a(a), .s(s), .y(y));\nendmodule\n"


def _remove_wire(vet) -> None:
    leaf = vet.module("leaf", instances=2)
    leaf.remove_assign("m")
    leaf.remove_wire("m")


NOT_COMPARED = {
    "disconnect": lambda vet: vet.module("mid").instance("u_l").disconnect("u", was="un"),
    "remove_assign": lambda vet: vet.module("leaf", instances=2).remove_assign("m"),
    "remove_wire": _remove_wire,
    "remove_port": lambda vet: vet.module("leaf", instances=2).remove_port("t"),
    "remove_param": lambda vet: vet.module("leaf", instances=2).remove_param("W"),
    "remove_instance": lambda vet: vet.module("mid").remove_instance("u_x"),
    "punch_port": lambda vet: vet.punch_port("pp", "input", to="top.u_m.u_l", all_instances=True),
    "propagate_param": lambda vet: vet.propagate_param("W", to="top.u_m.u_l"),
}


@pytest.mark.parametrize("op", NOT_COMPARED)
def test_these_operations_are_not_compared(tmp_path, op):
    vet = Design(tmp_path / "design", {"leaf": N_LEAF, "mid": N_MID, "top": N_TOP}).vet()
    with vet.group():
        NOT_COMPARED[op](vet)
    result = vet.finish()
    assert result.ok, result.report()
    assert result.files
    assert result.equivalence == []
    assert {status for _, status in log(vet)} == {"applied"}
