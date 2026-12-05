"""Stated limits of the chapter on limits that had no test (#106, stage 7).

Each test shows that a limit of the chapter is still a limit. A test that fails means that the
limit is gone or is stated wrongly, and the chapter has to change with it. Measured on 2026-12-05,
without Yosys. Where the claim is about the record of a comparison, Yosys is said to be there and
the engine fails, so the record shows whether the engine was asked (as L11 of stage 6 does).

L16 Operations that cancel each other. After `add_wire` and `remove_wire` of a name, a raw splice
    that declares the name again inside a generate block passes the structural check. The same
    declaration at the level of the module fails it. The comparison still judges the splice: with
    no Yosys and no waiver it is refused, and with a waiver its record is "waived".
L17 A module that is read from outside by a hierarchical name. A harmless raw splice in it gives
    the record "error", and the detail names the reader. The engine is not asked. With a waiver
    the record is "waived" and the sign-off passes. The names are found by one walk over each
    side, the edited design and the input design.
L18 A parameter value that an instance uses changes. A raw splice that changes the default, or
    `set_param` on the instance of a module that a harmless splice marks: the record of that
    module is "error", the detail names the parameter, and the engine is not asked for it.
L19 An attribute of a gate primitive. A raw splice that changes only the attribute is refused
    with no Yosys and no waiver. With a waiver the sign-off passes with no `expect`.
L20 Notes about unused signals. A signal at the level of the module and one of the same name in
    a generate block: the note of the one that is gone stays while the other is there. When the
    final design cannot be loaded, every note stays, also the note of a signal that is gone. No
    small edit was found that makes the load fail, so the test makes the load raise.
L21 What a waiver covers. When every logic operation and every raw splice of a module has a
    waiver, the record is "waived" whatever the engine says. One call without a waiver in the
    same module, and the answer of the engine decides. A waived splice that changes a port still
    fails the structural check.
L22 `replace_module` and `accept_types`. A port of another direction is refused, also when
    `accept_types` names it.
L23 `accept_types` on a port whose width is reported as zero. Alone, the swap is refused by a new
    diagnostic of the compiler, which does not name the two ports. In a group with a raw splice
    that retypes the connected nets, the swap goes through and the sign-off passes.
"""

from __future__ import annotations

import pytest

from hdl_vet import equiv
from hdl_vet.ops import VetError
from hdl_vet.slang_adapter import AdapterError
from override_design import Design

WHY = "the reviewer looked at it"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


@pytest.fixture
def failing_engine(monkeypatch):
    """Yosys is said to be there, and the engine fails: the record shows whether it was asked."""

    def engine(*args, **kwargs):
        raise RuntimeError("the engine was asked")

    monkeypatch.setattr(equiv, "available", lambda: True)
    monkeypatch.setattr(equiv, "check", engine)


def records(result) -> list[tuple[str, str]]:
    return [(r.module, r.status) for r in result.equivalence]


ASKED = "the check could not be run: RuntimeError: the engine was asked"


# --- L16: operations that cancel each other -------------------------------------------------------

CHILD = "module child #(parameter int K = 0) (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
ONE = "module top (input logic a, output logic y);\n  child u0 (.a(a), .y(y));\nendmodule\n"


@pytest.mark.parametrize("generate", [True, False], ids=["generate-block", "module-level"])
def test_after_a_pair_a_declaration_in_a_generate_block_is_not_seen_by_the_structural_check(tmp_path, generate):
    design = Design(tmp_path / "design", {"child": CHILD, "top": ONE})
    vet = design.vet()
    top = vet.module("top")
    top.add_wire("w2")
    top.remove_wire("w2")
    declared = b"  if (1) begin : g\n    logic w2;\n  end\n" if generate else b"  logic w2;\n"
    with pytest.raises(VetError) as caught:
        design.replace(vet, "top", b"  child u0", declared + b"  child u0")
    message = str(caught.value)
    assert message.startswith("splice top.sv: the equivalence check needs Yosys"), message
    design.replace(vet, "top", b"  child u0", declared + b"  child u0", waiver=WHY)
    result = vet.finish()
    assert [(r.op, r.status) for r in vet.log] == [("add_wire", "cancelled"), ("remove_wire", "cancelled")]
    assert records(result) == [("top", "waived")]
    if generate:
        assert result.ok, result.report()
    else:
        assert [str(c) for c in result.failed_checks] == [
            "remove_wire top w2: the declaration is still there in the final design"
        ]


# --- L17: a module that is read from outside ------------------------------------------------------

READ = "module leaf (input logic a, output logic y);\n  logic n;\n  assign n = a;\n  assign y = n;\nendmodule\n"
READER = (
    "module top (input logic a, output logic y, output logic z);\n"
    "  leaf u (.a(a), .y(y));\n  assign z = u.n;\nendmodule\n"
)
HARMLESS = (b"assign y = n;", b"assign y = n & 1'b1;")


@pytest.mark.parametrize("read", [True, False], ids=["read-from-outside", "not-read"])
def test_a_module_that_is_read_from_outside_is_an_error_without_asking_the_engine(tmp_path, failing_engine, read):
    top = READER if read else READER.replace("u.n", "a")
    design = Design(tmp_path / "design", {"leaf": READ, "top": top})
    vet = design.vet()
    assert vet.design.diagnostics() == []
    design.replace(vet, "leaf", *HARMLESS)
    result = vet.finish()
    (record,) = result.equivalence
    assert (record.module, record.status) == ("leaf", "error")
    assert not result.ok
    assert record.detail == ("top reads top.u.n, inside an instance of leaf" if read else ASKED)


def test_a_waiver_is_the_way_on_and_the_names_cost_one_walk_on_each_side(tmp_path, failing_engine, monkeypatch):
    design = Design(tmp_path / "design", {"leaf": READ, "top": READER})
    vet = design.vet()
    design.replace(vet, "leaf", *HARMLESS, waiver=WHY)
    kind = type(vet.design)
    walk = kind.hierarchical_refs
    walked: list[object] = []

    def counted(self):
        walked.append(self)
        return walk(self)

    monkeypatch.setattr(kind, "hierarchical_refs", counted)
    result = vet.finish()
    assert result.ok, result.report()
    assert records(result) == [("leaf", "waived")]
    assert len(walked) == 2
    assert vet.session.baseline in walked


# --- L18: a parameter value that an instance uses -------------------------------------------------

PLEAF = "module leaf #(parameter int K = 0) (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
PTOP = "module top (input logic a, output logic y);\n  leaf u (.a(a), .y(y));\nendmodule\n"
MOVED = (
    "the parameter K of leaf is 0 in the input design and 1 in the edited design at top.u: "
    "one value is used for both sides"
)


def test_a_splice_that_changes_a_default_that_an_instance_uses_is_an_error(tmp_path, failing_engine):
    design = Design(tmp_path / "design", {"leaf": PLEAF, "top": PTOP})
    vet = design.vet()
    design.replace(vet, "leaf", b"K = 0", b"K = 1")
    result = vet.finish()
    assert not result.ok
    assert [(r.module, r.status, r.detail) for r in result.equivalence] == [("leaf", "error", MOVED)]


@pytest.mark.parametrize("moved", [True, False], ids=["set-param", "no-set-param"])
def test_set_param_on_the_instance_of_a_compared_module_makes_its_record_an_error(tmp_path, failing_engine, moved):
    design = Design(tmp_path / "design", {"leaf": PLEAF, "top": PTOP})
    vet = design.vet()
    design.replace(vet, "leaf", b"assign y = a;", b"assign y = a & 1'b1;")
    if moved:
        vet.module("top").instance("u").set_param("K", 1)
    result = vet.finish()
    assert not result.ok
    leaf = [(r.module, r.status, r.detail) for r in result.equivalence if r.module == "leaf"]
    assert leaf == [("leaf", "error", MOVED if moved else ASKED)]


# --- L19: an attribute of a gate primitive --------------------------------------------------------

GATE = "module top (input logic a, input logic b, output logic y);\n  (* keep *) and g1 (y, a, b);\nendmodule\n"


def test_a_change_of_only_an_attribute_of_a_primitive_needs_a_waiver_and_no_expect(tmp_path):
    design = Design(tmp_path / "design", {"top": GATE})
    vet = design.vet()
    with pytest.raises(VetError) as caught:
        design.replace(vet, "top", b"(* keep *)", b"(* keep = 0 *)")
    message = str(caught.value)
    assert message.startswith("splice top.sv: the equivalence check needs Yosys"), message
    design.replace(vet, "top", b"(* keep *)", b"(* keep = 0 *)", waiver=WHY)
    result = vet.finish()
    assert result.ok, result.report()
    assert result.files
    assert result.unexpected_changes == []
    assert records(result) == [("top", "waived")]


# --- L20: notes about unused signals --------------------------------------------------------------

NLEAF = (
    "module leaf (input logic a, output logic y);\n"
    "  if (1) begin : g\n    logic dbg;\n  end\n"
    "  assign y = a;\nendmodule\n"
)
NTOP = "module top (input logic a, output logic y);\n  leaf u (.a(a), .y(y));\nendmodule\n"


def unused_and_gone(vet) -> None:
    """`dbg` at the level of the module is made unused, which leaves a note, and is then removed."""
    leaf = vet.module("leaf")
    leaf.add_wire("dbg")
    leaf.add_assign("dbg", "a")
    leaf.remove_assign("dbg")
    assert [n for n in vet.notes if "'dbg'" in n], vet.notes
    leaf.remove_wire("dbg")


@pytest.mark.parametrize("other", [True, False], ids=["generate-block-has-one", "no-other"])
def test_the_note_of_a_signal_that_is_gone_stays_while_one_of_its_name_in_a_generate_block_is_there(tmp_path, other):
    leaf = NLEAF if other else NLEAF.replace("    logic dbg;\n", "")
    vet = Design(tmp_path / "design", {"leaf": leaf, "top": NTOP}).vet()
    assert vet.design.diagnostics() == []
    unused_and_gone(vet)
    result = vet.finish()
    assert result.ok, result.report()
    assert len([n for n in result.notes if "unused variable 'dbg'" in n]) == (1 if other else 0), result.notes


@pytest.mark.parametrize("loads", [True, False], ids=["loads", "cannot-be-loaded"])
def test_every_note_stays_when_the_final_design_cannot_be_loaded(tmp_path, monkeypatch, loads):
    leaf = NLEAF.replace("    logic dbg;\n", "")
    vet = Design(tmp_path / "design", {"leaf": leaf, "top": NTOP}).vet()
    unused_and_gone(vet)
    vet.module("top").add_wire("keep")  # a change, so that the sign-off loads the final design

    def cannot(*args, **kwargs):
        raise AdapterError("the design cannot be loaded")

    if not loads:
        monkeypatch.setattr(vet.session, "_reload", cannot)
    result = vet.finish()
    assert result.ok is loads, result.report()
    assert len([n for n in result.notes if "unused variable 'dbg'" in n]) == (0 if loads else 1), result.notes


# --- L21: what a waiver covers --------------------------------------------------------------------

WTOP = (
    "module top (input logic a, input logic b, output logic y, output logic z);\n"
    "  leaf u (.a(a), .y(y));\n  assign z = b;\nendmodule\n"
)


class Refuted:
    """What the engine answers for every module."""

    status, detail, undefined_seen, inert_refused = "refuted", "the engine says refuted", False, False


@pytest.fixture
def refuting_engine(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: True)
    monkeypatch.setattr(equiv, "check", lambda *args, **kwargs: Refuted())


@pytest.mark.parametrize("both", [True, False], ids=["every-call-waived", "one-call-not-waived"])
def test_a_waiver_on_every_call_of_a_module_covers_its_comparison(tmp_path, refuting_engine, both):
    design = Design(tmp_path / "design", {"leaf": PLEAF, "top": WTOP})
    vet = design.vet()
    design.replace(vet, "top", b"assign z = b;", b"assign z = ~b;", waiver=WHY)
    vet.module("top").instance("u").connect("a", "a & b", was="a", **({"waiver": WHY} if both else {}))
    result = vet.finish()
    assert records(result) == [("top", "waived" if both else "refuted")]
    assert result.ok is both, result.report()


def test_a_waiver_covers_no_other_check(tmp_path, refuting_engine):
    design = Design(tmp_path / "design", {"leaf": PLEAF, "top": WTOP})
    vet = design.vet()
    design.replace(vet, "top", b"output logic z", b"output logic [1:0] z", waiver=WHY)
    result = vet.finish()
    assert records(result) == [("top", "waived")]
    assert not result.ok
    assert result.report().splitlines()[1] == "  unexpected change: port-changed top z: 'output 1' -> 'output 2'"


# --- L22: a port of another direction -------------------------------------------------------------

CELLS = {
    "c": "module c (input logic a, output logic y);\n  assign y = a;\nendmodule\n",
    "c_back": "module c_back (output bit a, input bit y);\n  assign a = y;\nendmodule\n",
    "top": "module top (input logic a, output logic y);\n  c u (.a(a), .y(y));\nendmodule\n",
}


def test_accept_types_does_not_accept_another_direction(tmp_path):
    vet = Design(tmp_path / "design", CELLS).vet()
    with pytest.raises(VetError) as caught:
        vet.module("top").instance("u").replace_module("c_back", waiver=WHY, accept_types=["a", "y"])
    message = str(caught.value)
    assert message.startswith("replace_module top.u: port 'a' of 'c' is an input but port 'a' of 'c_back' is an output")
    assert list(vet.log) == []


# --- L23: a port whose width is reported as zero --------------------------------------------------

ARRAYS = {
    "arr2_c": "module arr2_c (input logic clk, input logic d [2], output logic q [2]);\n"
    "  always_ff @(posedge clk) q <= d;\nendmodule\n",
    "arr8_c": "module arr8_c (input logic clk, input logic d [8], output logic q [8]);\n"
    "  always_ff @(posedge clk) q <= d;\nendmodule\n",
    "top": "module top (input logic clk, input logic a, output logic y);\n"
    "  logic da [2];\n  logic qa [2];\n"
    "  assign da[0] = a;\n  assign da[1] = a;\n  assign y = qa[0];\n"
    "  arr2_c u_c (.clk(clk), .d(da), .q(qa));\nendmodule\n",
}
NETS = (b"  logic da [2];\n  logic qa [2];", b"  logic da [8];\n  logic qa [8];")


def test_the_diagnostic_that_refuses_the_swap_does_not_name_the_ports(tmp_path):
    vet = Design(tmp_path / "design", ARRAYS).vet()
    assert vet.design.diagnostics() == []
    assert vet.session.baseline_snapshot()["top.u_c"].ports["d"] == ("input", 0)
    with pytest.raises(VetError) as caught:
        vet.module("top").instance("u_c").replace_module("arr8_c", waiver=WHY, accept_types=["d", "q"])
    message = str(caught.value)
    assert message.startswith("replace_module top.u_c: new error BadAssignment"), message
    assert "'d'" not in message and "'q'" not in message and "port" not in message, message
    assert list(vet.log) == []


def test_a_later_edit_in_the_group_that_retypes_the_nets_hides_the_diagnostic(tmp_path):
    design = Design(tmp_path / "design", ARRAYS)
    vet = design.vet()
    with vet.group():
        vet.module("top").instance("u_c").replace_module("arr8_c", waiver=WHY, accept_types=["d", "q"])
        design.replace(vet, "top", *NETS, waiver=WHY)
    result = vet.finish()
    assert result.ok, result.report()
    assert [(r.op, r.status) for r in vet.log] == [("replace_module", "applied")]
    assert result.new_diagnostics == []
