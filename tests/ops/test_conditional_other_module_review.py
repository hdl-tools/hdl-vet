"""A name of another module that only one configuration declares: what the review found (#178).

The review took the build of rules D22 to D27 (test_conditional_other_module.py), without Yosys.
For each finding it loaded the edited design again in the other configuration and showed the
error of the compiler. It found seven wrong acceptances of four kinds, one more in an operation
that the rules did not list, and three wrong refusals. No call crashed.

RULES

D28  `Instance.replace_module` looks at every name that the statement has AFTER the call: the new
     name of a port in `ports=`, the new name of a parameter in `params=`, and a name of
     `unconnected=`. A name that the call takes away (`drop_ports=`, `drop_params=`, the old name
     of a rename) is not looked at.
D29  `Vet.propagate_param` looks at every module on the path whose instance the call gives
     `.NAME(NAME)`, not at the last one only.
D30  `Vet.punch_port` is refused when a module on the path already has the port, declares it
     inside a conditional directive, and the call writes a connection to it.
D31  The port or the parameter is the one of the module itself. An explicit port of a non-ANSI
     list (`.extra_i(x)`) is one. A name of the same spelling inside a task, a function or a
     generate block of the module is none, and it does not make a call refused.
D32  A port or a parameter that a macro makes is refused when the macro is defined inside a
     conditional directive. An implementation is allowed to refuse every port and parameter that
     a macro makes.
D33  A directive around the whole module is no condition for its ports and parameters (D26) only
     when it has no other branch. With an `else` or an `elsif` the other configuration can have
     another module of the same name, and the name is refused.

THE SECOND REVIEW

A second, narrow review took the build of D28 to D33. It found three more wrong acceptances and
one wrong refusal. The wrong refusal was a parameter of a class inside the module, and D31 now
names a class too: a name inside a class of the module is none of the module.

D34  D26 and D33 need the whole module in one file. When the first or the last word of the module
     comes from a macro or from an included file, no directive counts as one around the whole
     module, and a port or a parameter inside any directive is refused.
D35  `Vet.punch_port` looks at the first module of the path as at the others: a port that it
     already declares inside a directive (D30), and the `signal=` that the call connects, which
     is an expression of that module (rules D1 to D21).

A third, short review took the build of D34 and D35. It found no wrong acceptance, no wrong
refusal and no crash. One older point stays: `punch_port` of an output with a `signal=` that the
last module declares inside a directive is refused by the plan of its assign, and the message
starts with `add_assign`, not with `punch_port`.

STATED LIMITS

- D33 sees the other branch of the same directive only. A second definition of the module in
  another file, or in a separate directive, is not seen.
- Not attacked by the review: interface ports and modports, type parameters, instance arrays,
  `.*` and `.name` connections, the `default=` of `propagate_param`, nested modules.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import CORE, FILES, RST_SYNC, TIMER, TOP, Design, statuses

WHY = "covered by the test tb_core"
SYNC2 = RST_SYNC.replace("module rst_sync ", "module rst_sync2 ")
EN = "  input  logic       en_i,\n"
EXTRA = "  input  logic       extra_i,\n"
# the reset port has another name in each configuration
SYNC2_RENAMED_PORT = "`ifdef E\n`define RN extra_i\n`else\n`define RN rst_ni\n`endif\n" + SYNC2.replace(
    "  input  logic rst_ni,\n", "`ifdef E\n  input  logic extra_i,\n`else\n  input  logic rst_ni,\n`endif\n"
).replace("negedge rst_ni", "negedge `RN").replace("!rst_ni", "!`RN")
SYNC2_DEBUG = SYNC2.replace(
    "  output logic rst_no\n", "  output logic rst_no\n`ifdef E\n  , output logic dbg_o\n`endif\n"
).replace("endmodule", "`ifdef E\n  assign dbg_o = 1'b0;\n`endif\nendmodule")
SYNC2_RENAMED_PARAM = "`ifdef E\n`define SN DEPTH\n`else\n`define SN STAGES\n`endif\n" + SYNC2.replace(
    "STAGES-", "`SN-"
).replace(
    "  parameter int STAGES = 2\n", "`ifdef E\n  parameter int DEPTH = 2\n`else\n  parameter int STAGES = 2\n`endif\n"
)
SYNC2_KEPT = SYNC2.replace("  input  logic rst_ni,\n", "`ifdef E\n  input  logic rst_ni,\n`endif\n")
CORE_PARAM = CORE.replace(
    "module core (", "module core #(\n`ifdef E\n  parameter int STAGES = 2\n`endif\n) (", 1
).replace(
    "rst_sync #(.STAGES(2)) u_sync", "rst_sync #(\n`ifdef E\n  .STAGES(STAGES)\n`else\n  .STAGES(2)\n`endif\n  ) u_sync"
)
TIMER_DEBUG = TIMER.replace(
    "  output logic       irq_o\n", "  output logic       irq_o\n`ifdef E\n  , output logic dbg_o\n`endif\n"
).replace("endmodule", "`ifdef E\n  assign dbg_o = en_i;\n`endif\nendmodule")
TIMER_BODY = TIMER.split(");\n", 1)[1]
TIMER_EXPLICIT = (
    "module timer (clk_i, rst_ni, en_i, count_o, irq_o\n`ifdef E\n  , .extra_i(x)\n`endif\n);\n"
    "  input  logic       clk_i;\n  input  logic       rst_ni;\n  input  logic       en_i;\n"
    "  output logic [7:0] count_o;\n  output logic       irq_o;\n`ifdef E\n  input  logic       x;\n`endif\n"
    + TIMER_BODY
)
TIMER_MACRO = "`ifdef E\n`define XP input logic extra_i,\n`else\n`define XP\n`endif\n" + TIMER.replace(
    EN, EN + "  `XP\n"
)
TIMER_TWICE = "`ifdef E\n" + TIMER.replace(EN, EN + EXTRA) + "`else\n" + TIMER + "`endif\n"
SYNC_TWICE = (
    "`ifdef E\n"
    + RST_SYNC.replace("  parameter int STAGES = 2\n", "  parameter int STAGES = 2,\n  parameter int EXTRA = 0\n")
    + "`else\n"
    + RST_SYNC
    + "`endif\n"
)
TIMER_TASK = TIMER.replace("endmodule", "`ifdef E\n  task t;\n    input logic en_i;\n  endtask\n`endif\nendmodule")
SYNC_BLOCK = RST_SYNC.replace(
    "endmodule", "`ifdef E\n  if (1) begin : g\n    localparam int STAGES = 1;\n  end\n`endif\nendmodule"
)


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def design_with(tmp_path: Path, **files: str) -> Design:
    design = Design(tmp_path / "design", {**FILES, **files})
    design.filelist.write_bytes(b"+define+E\n" + design.filelist.read_bytes())
    return design


def refused(design: Design, call, start: str, name: str) -> None:
    vet = Vet(Session(design.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        call(vet)
    message = str(caught.value)
    assert message.startswith(start), message
    assert repr(name) in message and "configuration" in message, message
    assert design.changed(vet) == set()


def taken(design: Design, call, op: str) -> None:
    vet = Vet(Session(design.filelist, top="top"))
    call(vet)
    assert [status for done, _, status in statuses(vet) if done == op] == ["applied"]


def u(vet: Vet, name: str):
    return vet.module("core").instance(name)


# --- D28 --------------------------------------------------------------------------------------------

WRITTEN = {
    "the-new-name-of-a-port": (SYNC2_RENAMED_PORT, {"ports": {"rst_ni": "extra_i"}}, "extra_i"),
    "an-unconnected-port": (SYNC2_DEBUG, {"unconnected": ["dbg_o"]}, "dbg_o"),
    "the-new-name-of-a-parameter": (SYNC2_RENAMED_PARAM, {"params": {"STAGES": "DEPTH"}}, "DEPTH"),
}


@pytest.mark.parametrize("case", WRITTEN)
def test_replace_module_looks_at_every_name_it_writes(tmp_path, case):
    text, options, name = WRITTEN[case]
    design = design_with(tmp_path, rst_sync2=text)
    call = lambda vet: u(vet, "u_slow").replace_module("rst_sync2", waiver=WHY, **options)  # noqa: E731
    refused(design, call, "replace_module core", name)


def test_replace_module_does_not_look_at_a_name_it_takes_away(tmp_path):
    """The other configuration has no `rst_ni`, and the statement names none after the call."""
    design = design_with(tmp_path, rst_sync2=SYNC2_KEPT)
    call = lambda vet: u(vet, "u_slow").replace_module("rst_sync2", drop_ports=["rst_ni"], waiver=WHY)  # noqa: E731
    vet = Vet(Session(design.filelist, top="top"))
    try:
        call(vet)
    except VetError as error:  # another rule can refuse the call, this one must not
        assert "configuration" not in str(error), str(error)


# --- D29, D30 ---------------------------------------------------------------------------------------


def test_propagate_param_looks_at_every_module_on_the_path(tmp_path):
    design = design_with(tmp_path, core=CORE_PARAM)
    call = lambda vet: vet.propagate_param("STAGES", "top.u_core.u_sync")  # noqa: E731
    refused(design, call, "propagate_param", "STAGES")


def test_punch_port_to_a_port_of_one_configuration_is_refused(tmp_path):
    design = design_with(tmp_path, timer=TIMER_DEBUG)
    call = lambda vet: vet.punch_port("dbg_o", "output", to="top.u_core.u_timer")  # noqa: E731
    refused(design, call, "punch_port", "dbg_o")


# --- D31, D32, D33 ----------------------------------------------------------------------------------

PORTS = {"an-explicit-port": TIMER_EXPLICIT, "a-port-of-a-macro": TIMER_MACRO, "another-branch": TIMER_TWICE}


@pytest.mark.parametrize("case", PORTS)
def test_connect_is_refused_however_the_port_is_declared(tmp_path, case):
    design = design_with(tmp_path, timer=PORTS[case])
    refused(design, lambda vet: u(vet, "u_timer").connect("extra_i", "en_i[1]"), "connect core", "extra_i")


def test_a_parameter_of_another_branch_of_the_module_is_refused(tmp_path):
    design = design_with(tmp_path, rst_sync=SYNC_TWICE)
    call = lambda vet: u(vet, "u_sync").set_param("EXTRA", 1, waiver=WHY)  # noqa: E731
    refused(design, call, "set_param core", "EXTRA")


def test_a_name_inside_a_task_is_no_port_of_the_module(tmp_path):
    design = design_with(tmp_path, timer=TIMER_TASK)
    taken(design, lambda vet: u(vet, "u_timer").connect("en_i", "en_i[1]", "en_i[0]", waiver=WHY), "connect")


def test_a_name_inside_a_generate_block_is_no_parameter_of_the_module(tmp_path):
    design = design_with(tmp_path, rst_sync=SYNC_BLOCK)
    taken(design, lambda vet: u(vet, "u_sync").set_param("STAGES", 3, 2, waiver=WHY), "set_param")


# --- D34, D35: the second review --------------------------------------------------------------------

TIMER_SPLIT = (
    "`define END_MOD endmodule\n`ifdef E\nmodule timer (\n" + EXTRA + "`endif\n`ifndef E\nmodule timer (\n`endif\n"
) + TIMER.split("module timer (\n", 1)[1].replace("endmodule", "`END_MOD")
TIMER_HEADER = (
    "`define HDR module\n`ifdef E\n"
    + TIMER.replace(EN, EN + EXTRA).replace("module timer", "`HDR timer")
    + "`else\n"
    + TIMER
    + "`endif\n"
)
EDGES = {"the-end-of-a-macro": TIMER_SPLIT, "the-start-of-a-macro": TIMER_HEADER}
TOP_PORT = TOP.replace("  input  logic [1:0] en_i,\n", "  input  logic [1:0] en_i,\n`ifdef E\n" + EXTRA + "`endif\n")
TOP_SIGNAL = TOP.replace("  core u_core (", "`ifdef E\n  logic sx;\n  assign sx = en_i[0];\n`endif\n  core u_core (")
SYNC_CLASS = RST_SYNC.replace(
    "endmodule", "`ifdef E\n  class cc #(parameter int STAGES = 1);\n  endclass\n`endif\nendmodule"
)


@pytest.mark.parametrize("case", EDGES)
def test_a_module_whose_first_or_last_word_is_of_a_macro_has_no_directive_around_it(tmp_path, case):
    design = design_with(tmp_path, timer=EDGES[case])
    refused(design, lambda vet: u(vet, "u_timer").connect("extra_i", "en_i[1]"), "connect core", "extra_i")


def test_punch_port_looks_at_a_port_of_the_first_module_of_the_path(tmp_path):
    design = design_with(tmp_path, top=TOP_PORT)
    call = lambda vet: vet.punch_port("extra_i", "input", to="top.u_core.u_timer")  # noqa: E731
    refused(design, call, "punch_port", "extra_i")


def test_punch_port_looks_at_the_signal_it_is_given(tmp_path):
    design = design_with(tmp_path, top=TOP_SIGNAL)
    call = lambda vet: vet.punch_port("extra_i", "input", to="top.u_core.u_timer", signal="sx")  # noqa: E731
    refused(design, call, "punch_port", "sx")


def test_a_name_inside_a_class_is_no_parameter_of_the_module(tmp_path):
    design = design_with(tmp_path, rst_sync=SYNC_CLASS)
    taken(design, lambda vet: u(vet, "u_sync").set_param("STAGES", 3, 2, waiver=WHY), "set_param")
