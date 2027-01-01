"""`punch_port` and `propagate_param` through named generate blocks (phase 9, item (b)).

Since #60 part 1 the instance operations reach an instance written inside a named generate block
(`instance("g_a.u_x", copies=N)`). `punch_port` and `propagate_param` did not: their path walk
refused any segment with an index, and for a named `if` block it said "module X has no instance
gen_dw", which is wrong. The phase 9 spike measured 19 refusals of 20 modules of demo_ss, 17 of
them for this reason.

RULES

PG1 The path `to` may go through named generate blocks, as the elaborated design names them:
    `top.m.g_if.u` for an `if` or `case` block, `top.m.g_lp[1].u` for a step of a loop, and blocks
    nested in one another. Each instance on the path is reached in the module that holds it by its
    block-qualified name (`g_if.u`, `g_lp.u`), as the instance operations reach it.
PG2 The connection is written in the one statement of the instance, so it reaches every copy that
    the statement elaborates into. A loop with more than one copy, or a module elaborated more than
    once for another reason, needs `all_instances=True` as before. The message names the copies.
PG3 An output through a module with more than one copy is refused, as before: several copies would
    drive one net.
PG4 A generate block without a name (`genblk1`) on the path is refused, and the message says to name
    the block, as for the instance operations.
PG5 A refusal never says that a module has no instance when the segment is a generate block of it.
    A name that is neither an instance nor a block of the module is refused as before.
PG6 `propagate_param` follows the same walk: it sets the parameter on an instance in a generate block
    with the instance operations' rules.
PG7 In the corpus, `punch_port` of an input to `bag_axil_guard` under the loop `gen_masters` of demo_ss
    signs off. (Most modules of demo_ss under a generate block are still refused, by the rule that
    every instance of a module on the path must be on the path: 34 of 45, measured.)
PG8 A generate block around an instance on the path that declares the port name, the signal or
    the parameter is refused: the new connection would bind to the block's own name.
PG9 An output punched again (the port exists and is driven by the connection from the path) is
    refused when two statements of the host have the same plain instance name in different blocks
    (`g_a.u`, `g_b.u`), or at module level and in a block (`u`, `g_b.u`): their drivers cannot be
    told apart. (Found by the review: a `wire` output then got two drivers and signed off "ok".)
PG10 Every refusal of `punch_port` and `propagate_param` starts with the operation, also one that the
    instance lookup gives (two statements with one block-qualified name).
PG11 A block or instance name written with a needless escape (`\\g$if `, `\\u$x `) is the same name as
    the plain spelling.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import Design

LEAF = "module leaf #(parameter int K = 0) (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
IF_MID = (
    "module mid #(parameter int W = 1) (input logic a, output logic y);\n"
    "  if (W > 0) begin : g_if\n    leaf u (.a(a), .y(y));\n  end\nendmodule\n"
)
LOOP_MID = (
    "module mid (input logic [1:0] a, output logic [1:0] y);\n"
    "  for (genvar i = 0; i < 2; i++) begin : g_lp\n    leaf u (.a(a[i]), .y(y[i]));\n  end\nendmodule\n"
)
UNNAMED_MID = (
    "module mid (input logic a, output logic y);\n  if (1) begin\n    leaf u (.a(a), .y(y));\n  end\nendmodule\n"
)
TOP = "module top (input logic a, output logic y);\n  mid m (.a(a), .y(y));\nendmodule\n"
LOOP_TOP = "module top (input logic [1:0] a, output logic [1:0] y);\n  mid m (.a(a), .y(y));\nendmodule\n"
NESTED_TOP = (
    "module top (input logic a, output logic y);\n  if (1) begin : g_t\n    mid m (.a(a), .y(y));\n  end\nendmodule\n"
)


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def vet_of(tmp_path, mid: str, top: str = TOP) -> tuple[Design, Vet]:
    d = Design(tmp_path / "d", {"leaf": LEAF, "mid": mid, "top": top})
    return d, d.vet()


def signs_off(vet: Vet) -> None:
    result = vet.finish()
    assert result.ok, result.report()


# --- PG1 -------------------------------------------------------------------------------------------


def test_an_input_through_a_named_if_block(tmp_path):
    d, vet = vet_of(tmp_path, IF_MID)
    vet.punch_port("spk", "input", to="top.m.g_if.u")
    signs_off(vet)
    assert "leaf u (.a(a), .y(y), .spk(spk))" in d.text(vet, "mid").replace("\n", " ").replace("  ", " ")
    assert "input" in d.text(vet, "leaf") and "spk" in d.text(vet, "leaf")


def test_an_output_through_a_named_if_block(tmp_path):
    d, vet = vet_of(tmp_path, IF_MID)
    vet.punch_port("tap", "output", to="top.m.g_if.u", signal="a")
    signs_off(vet)
    assert "tap" in d.text(vet, "top")


def test_a_path_through_nested_blocks_of_two_modules(tmp_path):
    d, vet = vet_of(tmp_path, IF_MID, NESTED_TOP)
    vet.punch_port("spk", "input", to="top.g_t.m.g_if.u")
    signs_off(vet)
    assert "spk" in d.text(vet, "mid") and "spk" in d.text(vet, "top")


# --- PG2, PG3 ----------------------------------------------------------------------------------------


def test_a_step_of_a_loop_needs_all_instances(tmp_path):
    _d, vet = vet_of(tmp_path, LOOP_MID, LOOP_TOP)
    with pytest.raises(VetError) as caught:
        vet.punch_port("spk", "input", to="top.m.g_lp[0].u")
    message = str(caught.value)
    assert message.startswith("punch_port spk: "), message
    assert "top.m.g_lp[0].u" in message and "top.m.g_lp[1].u" in message, message
    assert "all_instances=True" in message, message


def test_with_all_instances_every_copy_of_the_loop_is_connected(tmp_path):
    d, vet = vet_of(tmp_path, LOOP_MID, LOOP_TOP)
    vet.punch_port("spk", "input", to="top.m.g_lp[1].u", all_instances=True)
    signs_off(vet)
    assert d.text(vet, "mid").count(".spk(spk)") == 1


def test_an_output_through_a_loop_is_refused(tmp_path):
    _d, vet = vet_of(tmp_path, LOOP_MID, LOOP_TOP)
    with pytest.raises(VetError) as caught:
        vet.punch_port("tap", "output", to="top.m.g_lp[0].u", signal="a", all_instances=True)
    assert "several copies would drive one net" in str(caught.value), caught.value


# --- PG4, PG5 ----------------------------------------------------------------------------------------


def test_an_unnamed_block_says_to_name_it(tmp_path):
    _d, vet = vet_of(tmp_path, UNNAMED_MID)
    path = next(p for p in vet.module_paths("leaf"))
    with pytest.raises(VetError) as caught:
        vet.punch_port("spk", "input", to=path)
    message = str(caught.value)
    assert message.startswith("punch_port"), message
    assert "name" in message and "genblk" in message, message


def test_a_block_is_never_called_a_missing_instance(tmp_path):
    _d, vet = vet_of(tmp_path, IF_MID)
    with pytest.raises(VetError) as caught:
        vet.punch_port("spk", "input", to="top.m.g_if")
    assert "has no instance" not in str(caught.value), caught.value


def test_a_name_that_is_neither_is_refused_as_before(tmp_path):
    _d, vet = vet_of(tmp_path, IF_MID)
    with pytest.raises(VetError) as caught:
        vet.punch_port("spk", "input", to="top.m.g_nope.u")
    assert "has no instance 'g_nope'" in str(caught.value), caught.value


# --- PG6 ---------------------------------------------------------------------------------------------


def test_propagate_param_through_a_named_block(tmp_path):
    d, vet = vet_of(tmp_path, IF_MID)
    vet.propagate_param("K", to="top.m.g_if.u", default=0)
    signs_off(vet)
    assert "K" in d.text(vet, "mid")


# --- PG7 ---------------------------------------------------------------------------------------------


@pytest.mark.corpus
def test_an_input_to_bag_axil_guard_under_a_loop_of_the_corpus():
    import corpus  # tests/support

    (d,) = [d for d in corpus.designs() if d.id == "demo_ss-flat"]
    built = d.build(Path(__file__).resolve().parents[2] / ".corpus")
    vet = Vet(Session(built.filelist, top=built.top))
    path = next(p for p in vet.module_paths("bag_axil_guard") if ".gen_masters[" in p)
    vet.punch_port("spk_p", "input", to=path, all_instances=True)
    signs_off(vet)


# --- PG8 ---------------------------------------------------------------------------------------------

SHADOW_MID = (
    "module mid #(parameter int W = 1) (input logic a, output logic y);\n"
    "  if (W > 0) begin : g_if\n    logic {name};\n    assign {name} = 1'b0;\n"
    "    leaf u (.a(a), .y(y));\n  end\nendmodule\n"
)


def test_a_block_that_declares_the_port_name_is_refused(tmp_path):
    _d, vet = vet_of(tmp_path, SHADOW_MID.format(name="spk"))
    with pytest.raises(VetError) as caught:
        vet.punch_port("spk", "input", to="top.m.g_if.u")
    message = str(caught.value)
    assert message.startswith("punch_port"), message
    assert "g_if" in message and "spk" in message, message


def test_a_block_that_declares_the_parameter_is_refused(tmp_path):
    mid = IF_MID.replace("begin : g_if\n", "begin : g_if\n    localparam int K = 3;\n")
    _d, vet = vet_of(tmp_path, mid)
    with pytest.raises(VetError) as caught:
        vet.propagate_param("K", to="top.m.g_if.u", default=0)
    assert "g_if" in str(caught.value), caught.value


def test_a_block_that_declares_another_name_is_no_reason(tmp_path):
    _d, vet = vet_of(tmp_path, SHADOW_MID.format(name="other"))
    vet.punch_port("spk", "input", to="top.m.g_if.u")
    signs_off(vet)


# --- PG9 ---------------------------------------------------------------------------------------------

TWIN_MID = (
    "module mid (input logic a, output logic y, output logic z);\n"
    "  if (1) begin : g_a\n    leaf u (.a(a), .y(y));\n  end\n"
    "  if (1) begin : g_b\n    leaf2 u (.a(a), .y(z));\n  end\nendmodule\n"
)
TWIN_TOP = "module top (input logic a, output logic y, output logic z);\n  mid m (.a(a), .y(y), .z(z));\nendmodule\n"


def test_an_output_punched_again_past_twin_names_is_refused(tmp_path):
    leaf2 = "module leaf2 (input logic a, output logic y);\n  assign y = ~a;\nendmodule\n"
    d = Design(tmp_path / "d", {"leaf": LEAF, "leaf2": leaf2, "mid": TWIN_MID, "top": TWIN_TOP})
    vet = d.vet()
    vet.punch_port("tap", "output", to="top.m.g_a.u", signal="a")
    with pytest.raises(VetError) as caught:
        vet.punch_port("tap", "output", to="top.m.g_a.u", signal="a")
    assert str(caught.value).startswith("punch_port tap: "), caught.value


def test_a_module_level_instance_with_a_twin_in_a_block_is_refused(tmp_path):
    leaf2 = (
        "module leaf2 (input logic a, output logic y, output wire tap);\n"
        "  assign y = ~a;\n  assign tap = ~a;\nendmodule\n"
    )
    mid = (
        "module mid (input logic a, output logic y, output logic z, output wire tap);\n"
        "  leaf u (.a(a), .y(y));\n"
        "  if (1) begin : g_b\n    leaf2 u (.a(a), .y(z), .tap(tap));\n  end\nendmodule\n"
    )
    top = (
        "module top (input logic a, output logic y, output logic z);\n"
        "  mid m (.a(a), .y(y), .z(z), .tap());\nendmodule\n"
    )
    d = Design(tmp_path / "d", {"leaf": LEAF, "leaf2": leaf2, "mid": mid, "top": top})
    vet = d.vet()
    with pytest.raises(VetError) as caught:
        vet.punch_port("tap", "output", to="top.m.u", signal="a", type="wire")
    assert str(caught.value).startswith("punch_port tap: "), caught.value


# --- PG10, PG11 --------------------------------------------------------------------------------------


def test_two_statements_with_one_block_name_are_refused_with_the_operation(tmp_path):
    mid = (
        "module mid #(parameter int W = 1) (input logic a, output logic y);\n"
        "  if (W > 0) begin : g\n    leaf u (.a(a), .y(y));\n  end\n"
        "  else begin : g\n    leaf u (.a(a), .y(y));\n  end\nendmodule\n"
    )
    _d, vet = vet_of(tmp_path, mid)
    with pytest.raises(VetError) as caught:
        vet.punch_port("spk", "input", to="top.m.g.u")
    assert str(caught.value).startswith("punch_port"), caught.value


def test_a_needless_escape_is_the_plain_name(tmp_path):
    mid = IF_MID.replace("begin : g_if", "begin : g$if").replace("leaf u ", "leaf u$x ")
    d, vet = vet_of(tmp_path, mid)
    vet.punch_port("spk", "input", to="top.m.\\g$if .\\u$x ")
    signs_off(vet)
    assert "spk" in d.text(vet, "leaf")
