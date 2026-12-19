"""Stated limits whose named test showed only a part of the item (#106, the audit of 2026-12-19).

When no item of the chapter on limits was `open` any more, a fresh reviewer read the body of every
named test against its item. For most items the test shows the claim. For the items here it showed a
part, or a near case, and several of these claims are holes: an "is not seen" that no test held in
place. A test that fails means that the limit is gone or is stated wrongly, and the chapter has to
change with it.

Y1  "A driver through a port of an instance that is like another": a driver that such a signal loses
    in the run is not reported. The same loss without the like instance is reported.
Y2  "An expression that names something of one configuration": a name that every configuration
    declares, with another meaning in the other one, is taken. An expression that stands inside the
    same directive as the declaration is refused too.
Y3  "A port, a parameter or a module of one configuration": a second definition of the module in
    another file, for the other configuration, is not seen.
Y4  "The proof of a pin reads procedural code as hardware": a read before the write in `always_comb`
    and a `static` variable of a function.
Y5  "Time": the limit is 300 seconds for a comparison and 120 for the proof of a pin.
Y6  "Flops are matched by name": an edit that renames a flop and adds a flop of its own to the same
    output is a wrong "proved".
Y7  "More that makes the first step start undefined": a flop whose name is no plain word.
Y8  "A report that cannot be made": when the report of undefined values passes its budget, the engine
    says "proved" and that it could not tell.
Y9  "A folder that cannot be read": its part of a path stays as the file list spelled it.

Smaller claims of items whose main claim had a test:

Z1  A `fork` without a delay gives "error".
Z2  "A loop that is none": a shift and a comparison.
Z3  A cell whose bypass is active at 1 is "refuted".
Z4  A parent with an instance array gets no proof of a pin, and a module that drives its own input
    port of net type stops every such proof in the design.
Z5  A constant zero divisor on an output port is an undefined value that can be seen.
Z6  A new order of the ports is reported for a parent that connects by position, and is no change
    for one that connects by name. A change of the signedness is reported for both. The chapter
    said that the order is reported in every case.
Z7  A quote, a dollar sign, a backslash or a line break in a file name or an include folder.
Z8  A changed connection and a changed type of a checker instance are changes of the structure.
Z9  An inout port that lost its driver inside an instance is reported also when the other side still
    drives it.
"""

from __future__ import annotations

import inspect
import os
from pathlib import Path

import pytest

from equiv_designs import run
from hdl_vet import equiv, equiv_pin
from hdl_vet.ops import Vet, VetError
from hdl_vet.paths import Spelling
from hdl_vet.session import Session
from override_design import CORE, FILES, TIMER, Design, needs_yosys, records, statuses, with_enable

# --- Y1 ----------------------------------------------------------------------------------------------

IFC = "interface ifc;\n  logic w;\nendinterface\n"
DRIVERS = (
    "module M0 #(parameter int K = 0) (input logic a, ifc p);\n  assign p.w = a;\nendmodule\n"
    "module M1 (input logic a, ifc p);\n  M0 c5 (.a(a), .p(p));\nendmodule\n"
)
M2 = (
    "module M2 (input logic a, ifc p);\n"
    "  ifc i0 ();\n  ifc i1 ();\n  M0 c0 (.a(a), .p(i0));\n  M1 c (.a(a), .p(i1));\n"
    "endmodule\n"
)
IFC_TOP = (
    "module top (input logic a, output logic y);\n"
    "  ifc i0 ();\n  M2 c0 (.a(a), .p(i0));\n  M1 c1 (.a(a), .p(i0));\n  assign y = i0.w;\n"
    "endmodule\n"
)


@pytest.mark.parametrize(("param", "seen"), [("", False), (" #(.K(1))", True)], ids=["like-another", "like-no-other"])
def test_a_driver_that_such_a_signal_loses_later_is_not_seen(tmp_path, param, seen):
    """Y1: `top.c1.c5` drives `top.i0.w`, and the run removes it. `M2.c0` is the like of it, or is not."""
    files = {"ifc": IFC, "drivers": DRIVERS, "m2": M2.replace("M0 c0", f"M0{param} c0"), "top": IFC_TOP}
    vet = Design(tmp_path / "d", files).vet()
    vet.module("M1", instances=2).remove_instance("c5")
    assert (("top.i0", "ifc", "w") in vet.finish().undriven_instances) is seen


# --- Y2, Y3 ------------------------------------------------------------------------------------------

FLOATING = "  logic       floating;\n"


def with_e(tmp_path: Path, files: dict[str, str]) -> Vet:
    design = Design(tmp_path / "design", files)
    design.filelist.write_bytes(b"+define+E\n" + design.filelist.read_bytes())
    return Vet(Session(design.filelist, top="top"))


def test_a_name_with_another_meaning_in_the_other_configuration_is_taken(tmp_path):
    """Y2: LP is 1 with E, and 0 without it."""
    core = "localparam logic LP = 1'b1;\n" + CORE.replace(
        FLOATING, FLOATING + "`ifndef E\n  localparam logic LP = 1'b0;\n`endif\n"
    )
    vet = with_e(tmp_path, {**FILES, "core": core})
    vet.module("core").add_assign("floating", "LP", waiver="covered by tb_core")
    assert statuses(vet) == [("add_assign", "core", "applied")]


def test_an_expression_inside_the_same_directive_is_refused_too(tmp_path):
    """Y2: the instance and `only_e` stand in one directive, so the edit would compile in both."""
    inside = "`ifdef E\n  logic only_e;\n  assign only_e = en_i[0];\n  leaf u_leaf (.a_i(en_i[1]));\n`endif\n"
    leaf = "module leaf (input logic a_i);\nendmodule\n"
    vet = with_e(tmp_path, {"leaf": leaf, **FILES, "core": CORE.replace(FLOATING, FLOATING + inside)})
    with pytest.raises(VetError, match=r"'only_e'.*configuration"):
        vet.module("core").instance("u_leaf").connect("a_i", "only_e")


def test_a_second_definition_of_the_module_in_another_file_is_not_seen(tmp_path):
    """Y3: without E the module has no port `extra_i`, so the edited design does not compile there."""
    with_port = TIMER.replace("  input  logic       en_i,\n", "  input  logic       en_i,\n  input  logic extra_i,\n")
    files = {
        "timer_e": f"`ifdef E\n{with_port}`endif\n",
        "timer_other": f"`ifndef E\n{TIMER}`endif\n",
        **{name: text for name, text in FILES.items() if name != "timer"},
    }
    vet = with_e(tmp_path, files)
    vet.module("core").instance("u_timer").connect("extra_i", "en_i[1]")
    assert statuses(vet) == [("connect", "core.u_timer", "applied")]


# --- Y5 ----------------------------------------------------------------------------------------------


def default_timeout(function) -> float:
    return inspect.signature(function).parameters["timeout"].default


def test_the_time_limits_are_those_of_the_manual():
    """Y5: that a run past the limit is an error is in test_equiv.py."""
    assert default_timeout(equiv.check) == 300.0
    assert default_timeout(equiv_pin.check) == 120.0


# --- Y6, Y7, Y8 --------------------------------------------------------------------------------------

PORTS = "input logic clk, input logic d, output logic q, output logic o"
OWN = "  logic a;\n  always_ff @(posedge clk) a <= a;\n"


def module(body: str) -> str:
    return f"module m ({PORTS});\n{body}endmodule\n"


@needs_yosys
@pytest.mark.parametrize(("name", "status"), [("b", "proved"), ("g", "refuted")], ids=["renamed", "same-name"])
def test_a_renamed_flop_hides_a_flop_that_the_edit_adds_to_the_same_output(tmp_path, name, status):
    """Y6: a wrong "proved" when the flop is renamed; with the name kept the added flop is seen.

    The flop also decides `o`, or the proof before the first step refutes the pair. `o` shows it inverted,
    or the name `o` itself would make the two flops partners.
    """
    gold = module("  logic g;\n  always_ff @(posedge clk) g <= d;\n  assign q = g;\n  assign o = ~g;\n")
    gate = module(
        f"  logic {name};\n  always_ff @(posedge clk) {name} <= d;\n{OWN}"
        f"  assign q = {name} ^ a;\n  assign o = ~{name};\n"
    )
    result = run(tmp_path, (gold,), (gate,), "m")
    assert result.status == status, result


@needs_yosys
@pytest.mark.parametrize(("name", "status"), [(r"\r+1 ", "proved"), ("r", "refuted")], ids=["escaped", "plain"])
def test_a_flop_with_an_escaped_name_makes_the_first_step_start_undefined(tmp_path, name, status):
    """Y7: it shows as the limit of that mode, a flop that the gate adds to `o` is not seen."""
    shared = f"  logic h, {name};\n  always_ff @(posedge clk) h <= d;\n  always_ff @(posedge clk) {name}<= ~d;\n"
    gold = module(shared + f"  assign q = ~{name};\n  assign o = h;\n")
    gate = module(shared + OWN + f"  assign q = ~{name};\n  assign o = h ^ a;\n")
    result = run(tmp_path, (gold,), (gate,), "m")
    assert result.status == status, result


@needs_yosys
def test_a_report_that_passes_its_budget_could_not_tell(tmp_path, monkeypatch):
    """Y8: the sign-off makes an error of it (test_proof_reuse_review.py)."""
    monkeypatch.setattr(equiv, "_REPORT_TIMEOUT", 0.01)
    text = module("  logic u;\n  assign q = u;\n  assign o = d;\n")
    result = run(tmp_path, (text,), (text,), "m")
    assert result.status == "proved", result
    assert "could not tell whether the gold has undefined values" in result.detail, result
    assert result.undefined_seen, result


# --- Y9 ----------------------------------------------------------------------------------------------


def test_a_folder_that_cannot_be_read_leaves_the_spelling_of_the_file_list(tmp_path, monkeypatch):
    """Y9: `Rtl` is on the disk and the file list says `rtl`."""
    (tmp_path / "Rtl").mkdir()
    assert Spelling()(tmp_path / "rtl").name == "Rtl"
    real, unreadable = os.scandir, Spelling()(tmp_path)

    def scandir(path="."):
        if Path(path) == unreadable:
            raise PermissionError(path)
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    assert Spelling()(tmp_path / "rtl").name == "rtl"


# --- the smaller claims of the audit ---------------------------------------------------------------


@needs_yosys
@pytest.mark.parametrize(("pair", "status"), [(("fork", "join"), "error"), (("begin", "end"), "proved")])
def test_a_fork_without_a_delay_is_an_error_too(tmp_path, pair, status):
    """Z1: the case in test_limits_pinned.py also holds a delay, which is an error of its own."""
    fork = f'  initial begin\n    {pair[0]}\n      $display("one");\n    {pair[1]}\n  end\n'
    gold = module(fork + "  assign q = d;\n  assign o = d;\n")
    result = run(tmp_path, (gold,), (gold.replace("assign q = d;", "assign q = d & 1'b1;"),), "m")
    assert result.status == status, result


@needs_yosys
@pytest.mark.parametrize(
    "body",
    [
        # bit i of `s` is made from the bits below it only
        "  logic [3:0] s;\n  assign s = {s[2:0], d} << d;\n  assign q = s[3];\n",
        # this is `d >= clk`: `t` is the low bit of the left side, and the low bit of the right side is 0
        "  logic t;\n  assign t = {d, t} >= {clk, 1'b0};\n  assign q = t;\n",
    ],
    ids=["shift", "comparison"],
)
def test_a_vector_through_a_shift_or_a_comparison_is_an_error_although_it_is_no_loop(tmp_path, body):
    """Z2."""
    text = module(body + "  assign o = d;\n")
    result = run(tmp_path, (text,), (text,), "m")
    assert result.status == "error", result
    assert "combinational loop" in result.detail, result


BYPASS_AT_1 = (
    "module low_cell (input logic d_i, input logic byp_i, output logic q_o);\n"
    "  assign q_o = byp_i ? d_i : 1'b0;\n"
    "endmodule\n"
)


@needs_yosys
def test_a_cell_whose_bypass_is_active_at_1_is_refuted(tmp_path):
    """Z3."""
    vet = Design(tmp_path / "d", {"low_cell": BYPASS_AT_1, **FILES}).vet()
    with_enable(vet).insert_cell_on_net(
        "rst_sync_n", "low_cell", name="u_low", data_in="d_i", data_out="q_o", enable_pin="byp_i", enable="test_en_i"
    )
    assert ("core", "refuted") in records(vet.finish())


PIN_TOP = "module top (input logic clk_i, input logic rst_ni, input logic [1:0] en_i);\n"
ARRAY = "  buf_cell u_a [1:0] (.a_i(en_i), .y_o());\n"
BUF_CELL = "module buf_cell (input logic a_i, output logic y_o);\n  assign y_o = a_i;\nendmodule\n"
DRIVES_INPUT = "module back (input wire a_i);\n  assign a_i = 1'b0;\nendmodule\n"


@needs_yosys
@pytest.mark.parametrize(
    ("extra", "status"),
    [
        ("  buf_cell u_one (.a_i(en_i[0]), .y_o());\n", "off"),
        (ARRAY, "not off"),
        ("  back_user u_back ();\n", "not off"),
    ],
    ids=["one-instance", "instance-array", "a-module-elsewhere-that-drives-its-input"],
)
def test_a_parent_that_gets_no_proof_of_a_pin(tmp_path, extra, status):
    """Z4: the pin is 0 for every value, so it is off when there is a proof."""
    files = {
        "buf_cell": BUF_CELL,
        "back": DRIVES_INPUT,
        "back_user": "module back_user;\n  wire w;\n  back u_b (.a_i(w));\nendmodule\n",
        **FILES,
        "core": CORE.replace(FLOATING, FLOATING + extra),
    }
    vet = Design(tmp_path / "d", files).vet()
    vet.punch_port("test_en_i", "input", to="top.u_core")
    vet.module("timer").add_port("test_en_i", "input")
    vet.module("timer").override_net("irq_o", "1'b0", enable="test_en_i")
    vet.module("core").instance("u_timer").connect("test_en_i", "en_i[1] & ~en_i[1]")
    result = vet.finish()
    assert {(e.module, e.instance): e.status for e in result.enables}[("core", "u_timer")] == status, result.report()


@needs_yosys
def test_a_constant_zero_divisor_on_a_port_is_an_undefined_value_that_is_seen(tmp_path):
    """Z5: the edit leaves the undefined value where it is. The sign-off makes an "error" of such a "proved"."""
    text = module("  assign q = ^({3'b0, d} / 4'd0);\n  assign o = d;\n")
    result = run(tmp_path, (text,), (text.replace("assign o = d;", "assign o = d & 1'b1;"),), "m")
    assert result.status == "proved" and result.undefined_seen, result


LEAF = "module leaf (input logic b, input logic c, output logic y);\n  assign y = b & ~c;\nendmodule\n"
ORDER = (b"input logic b, input logic c", b"input logic c, input logic b")
SIGN = (b"input logic b,", b"input logic signed b,")
CONNECTED = ["connection-changed", "connection-changed"]


@pytest.mark.parametrize(
    ("connections", "edit", "kinds"),
    [
        ("a, e, y", ORDER, CONNECTED),
        (".b(a), .c(e), .y(y)", ORDER, []),
        ("a, e, y", SIGN, ["port-type-changed"]),
        (".b(a), .c(e), .y(y)", SIGN, ["port-type-changed"]),
    ],
    ids=["order-by-position", "order-by-name", "sign-by-position", "sign-by-name"],
)
def test_the_structure_reports_a_port_change_that_a_parent_sees(tmp_path, connections, edit, kinds):
    """Z6: a new order changes nothing for a parent that connects by name."""
    top = f"module top (input logic a, input logic e, output logic y);\n  leaf u_l ({connections});\nendmodule\n"
    design = Design(tmp_path / "d", {"leaf": LEAF, "top": top})
    vet = design.vet()
    design.replace(vet, "leaf", *edit, waiver="a test of the structure")
    result = vet.finish()
    assert [change.kind for change in result.changes] == kinds, result.report()
    assert result.ok == (kinds == []), result.report()


SIGNS = ['"', "$", "\n"] + ([] if os.name == "nt" else ["\\"])  # on Windows a backslash separates folders


@pytest.mark.parametrize("sign", SIGNS)
@pytest.mark.parametrize("what", ["file", "folder"])
def test_a_path_with_a_sign_that_yosys_reads_is_refused(tmp_path, sign, what):
    """Z7: the list is refused before a file is opened, so no such file has to exist."""
    path = f"x/a{sign}b"
    side = equiv.Source([path]) if what == "file" else equiv.Source([], incdirs=[path])
    with pytest.raises(equiv._Refused, match="Yosys cannot take"):
        equiv._write_list(tmp_path / "x.f", side, equiv._posix)


CHECKERS = (
    "checker c1 (logic v);\n  assert final (v);\nendchecker\nchecker c2 (logic v);\n  assert final (!v);\nendchecker\n"
)


@pytest.mark.parametrize(
    ("new", "kind"),
    [(b"c1 u_c (b);", "connection-changed"), (b"c2 u_c (a);", "module-changed")],
    ids=["connection", "type"],
)
def test_a_change_of_a_checker_instance_is_a_change_of_the_structure(tmp_path, new, kind):
    """Z8."""
    top = (
        CHECKERS
        + "module top (input logic a, input logic b, output logic y);\n  c1 u_c (a);\n  assign y = a;\nendmodule\n"
    )
    design = Design(tmp_path / "d", {"top": top})
    vet = design.vet()
    design.replace(vet, "top", b"c1 u_c (a);", new, waiver="a test of the structure")
    result = vet.finish()
    assert [(change.kind, change.path) for change in result.changes] == [(kind, "top.u_c")], result.report()
    assert not result.ok


def test_an_inout_port_is_reported_also_when_the_other_side_still_drives_it(tmp_path):
    """Z9: a wrong failure; `top` drives `w` before and after."""
    drv = (
        "module drv #(parameter int MODE = 0) (input logic a, inout wire p);\n"
        "  if (MODE != 1) begin : g0\n    assign p = a;\n  end\n"
        "endmodule\n"
    )
    top = (
        "module top (input logic a, output logic y);\n  wire w;\n  assign w = a;\n"
        "  drv #(.MODE(0)) d0 (.a(a), .p(w));\n  assign y = w;\nendmodule\n"
    )
    vet = Design(tmp_path / "d", {"drv": drv, "top": top}).vet()
    vet.module("top").instance("d0").set_param("MODE", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.undriven_instances == [("top.d0", "drv", "p")]
