"""The name of a port, a parameter or a module that only one configuration declares (issue #178).

Rules D1 to D21 (test_conditional_names.py and its two review files) look at the names of an
expression that a call writes. Some arguments are no expression: they are the NAME of a port or
of a parameter of another module, or the name of a module. Nothing looked at where such a name is
declared. With the file list holding `+define+E`:

    module timer (
      input  logic en_i,
    `ifdef E
      input  logic extra_i,
    `endif
      ...

`vet.module("core").instance("u_timer").connect("extra_i", "en_i[1]")` was accepted. The text
`.extra_i(en_i[1])` stands outside every directive, and without E the design does not compile
(PortDoesNotExist). The sign-off of the loaded configuration said ok. The owner decided on
2026-11-29 to refuse such a name.

RULES

D22  `Instance.connect` is refused when the module of the instance declares the port inside a
     conditional directive.
D23  `Instance.set_param` and `Vet.propagate_param` are refused when the module of the instance
     declares the parameter inside a conditional directive.
D24  `Instance.replace_module` is refused when the new module is declared inside a conditional
     directive. It is also refused when the new module declares, inside a conditional directive,
     a port or a parameter that the instance statement names after the call: a key of `connect=`,
     a key of `set_params=`, or a connection or a parameter value that the statement keeps.
D25  `Module.insert_cell_on_net` is refused when the cell is declared inside a conditional
     directive, and when the cell declares inside one a port or a parameter that the call
     writes: `data_in`, `data_out`, `enable_pin`, a key of `connect=`, a name of `unconnected=`,
     a key of `params=`.
D26  What "inside a conditional directive" means is what D13 and D14 say: the place counts
     through an include and through a macro, and an include guard is no directive. For a port or
     a parameter, a directive around the whole module that declares it is no condition: the
     instance and its module go together. For a module that a call names (D24, D25) every
     directive counts except an include guard. A port that comes from an included file is
     refused by an older rule of `connect`, whatever stands around the include line.
D27  The refusal starts with the operation and the edited module, names the port, the parameter
     or the module, and says that another configuration may not have it. Nothing is changed.

STATED LIMITS

- A call is refused also when the instance statement already names the port or the parameter
  and the call only changes its value. The statement can stand inside the same directive, and
  the rule does not look.
- A name that every configuration declares, once in each branch of a directive, is refused.
- `Instance.disconnect` and the removals write no name, and they are not looked at.
- Still open from #178: a field of a struct that an expression reaches through parentheses, a
  call, a cast, the key of an assignment pattern or a constant of a package. That is the last
  stated limit of test_conditional_scope_review.py.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import FILES, RST_SYNC, TIMER, Design, statuses, with_enable

WHY = "covered by the test tb_core"
E = "`ifdef E\n{}`endif\n"
TIMER_X = TIMER.replace(
    "  input  logic       en_i,\n", "  input  logic       en_i,\n" + E.format("  input  logic       extra_i,\n")
)
SYNC_X = RST_SYNC.replace(
    "  parameter int STAGES = 2\n", "  parameter int STAGES = 2\n" + E.format("  , parameter int EXTRA = 0\n")
)
SYNC2 = RST_SYNC.replace("module rst_sync ", "module rst_sync2 ")
SYNC2_PORT = SYNC2.replace(
    "  input  logic rst_ni,\n", "  input  logic rst_ni,\n" + E.format("  input  logic extra_i,\n")
)
SYNC2_PARAM = SYNC_X.replace("module rst_sync ", "module rst_sync2 ")
# the new module declares `rst_ni`, which the statement keeps, in a directive
SYNC2_KEPT = SYNC2.replace("  input  logic rst_ni,\n", E.format("  input  logic rst_ni,\n"))
# the new module declares `STAGES`, whose value the statement keeps, in a directive
SYNC2_KEPT_PARAM = SYNC2.replace("  parameter int STAGES = 2\n", E.format("  parameter int STAGES = 2\n"))
SCAN = (
    "module scan_cell (input logic d_i, input logic se_i,\n{si}  output logic q_o, output logic so_o);\n"
    "  assign q_o = se_i ? {mux} : d_i;\n"
    "  assign so_o = q_o;\n"
    "endmodule\n"
)
SCAN_PLAIN = SCAN.format(si="  input logic si_i,\n", mux="si_i")
SCAN_PIN = "`ifndef E\n`define SI 1'b0\n`else\n`define SI si_i\n`endif\n" + SCAN.format(
    si=E.format("  input logic si_i,\n"), mux="`SI"
)
BUS = (
    "module iso_bus #(parameter int W = 1{more})\n"
    "  (input logic [W-1:0] d_i, input logic iso_i, output logic [W-1:0] q_o);\n"
    "  assign q_o = iso_i ? '0 : d_i;\n"
    "endmodule\n"
)
BUS_PARAM = BUS.format(more="\n" + E.format("  , parameter int EXTRA = 0\n"))


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def design_with(tmp_path: Path, **files: str) -> Design:
    design = Design(tmp_path / "design", {**FILES, **files})
    design.filelist.write_bytes(b"+define+E\n" + design.filelist.read_bytes())
    return design


def refused(design: Design, call, op: str, name: str, start: str | None = None) -> str:
    vet = Vet(Session(design.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        call(vet)
    message = str(caught.value)
    assert message.startswith(start or f"{op} core"), message
    assert repr(name) in message and "configuration" in message, message
    assert design.changed(vet) == set()
    assert [status for done, _, status in statuses(vet) if done == op] == []
    return message


def taken(design: Design, call, op: str) -> None:
    vet = Vet(Session(design.filelist, top="top"))
    call(vet)
    assert [status for done, _, status in statuses(vet) if done == op] == ["applied"]


def u(name: str):
    return lambda vet: vet.module("core").instance(name)


def cell(vet: Vet, module: str, **more: object) -> None:
    given: dict[str, object] = {
        "name": "u_cell",
        "data_in": "d_i",
        "data_out": "q_o",
        "enable_pin": "iso_i",
        "enable": "test_en_i",
        "waiver": WHY,
    }
    given.update(more)
    with_enable(vet).insert_cell_on_net("rst_sync_n", module, **given)


# --- D22 --------------------------------------------------------------------------------------------


def test_connect_to_a_port_of_one_configuration_is_refused(tmp_path):
    design = design_with(tmp_path, timer=TIMER_X)
    message = refused(design, lambda vet: u("u_timer")(vet).connect("extra_i", "en_i[1]"), "connect", "extra_i")
    assert "`ifdef E" in message, message


def test_connect_to_a_port_that_every_configuration_has_is_taken(tmp_path):
    design = design_with(tmp_path, timer=TIMER_X)
    taken(design, lambda vet: u("u_timer")(vet).connect("en_i", "en_i[1]", "en_i[0]", waiver=WHY), "connect")


# --- D23 --------------------------------------------------------------------------------------------


def test_set_param_of_a_parameter_of_one_configuration_is_refused(tmp_path):
    design = design_with(tmp_path, rst_sync=SYNC_X)
    refused(design, lambda vet: u("u_sync")(vet).set_param("EXTRA", 1, waiver=WHY), "set_param", "EXTRA")


def test_propagate_param_of_a_parameter_of_one_configuration_is_refused(tmp_path):
    design = design_with(tmp_path, rst_sync=SYNC_X)
    call = lambda vet: vet.propagate_param("EXTRA", "top.u_core.u_sync")  # noqa: E731
    refused(design, call, "propagate_param", "EXTRA", start="propagate_param")


def test_set_param_of_a_parameter_that_every_configuration_has_is_taken(tmp_path):
    design = design_with(tmp_path, rst_sync=SYNC_X)
    taken(design, lambda vet: u("u_sync")(vet).set_param("STAGES", 3, 2, waiver=WHY), "set_param")


# --- D24 --------------------------------------------------------------------------------------------

REPLACED = {
    "the-module": (E.format(SYNC2), {}, "rst_sync2"),
    "a-port-of-connect": (SYNC2_PORT, {"connect": {"extra_i": "1'b0"}}, "extra_i"),
    "a-parameter-of-set_params": (SYNC2_PARAM, {"set_params": {"EXTRA": 1}}, "EXTRA"),
    "a-port-that-is-kept": (SYNC2_KEPT, {}, "rst_ni"),
    "a-parameter-that-is-kept": (SYNC2_KEPT_PARAM, {}, "STAGES"),
}


@pytest.mark.parametrize("case", REPLACED)
def test_replace_module_to_a_name_of_one_configuration_is_refused(tmp_path, case):
    text, options, name = REPLACED[case]
    design = design_with(tmp_path, rst_sync2=text)
    call = lambda vet: u("u_slow")(vet).replace_module("rst_sync2", waiver=WHY, **options)  # noqa: E731
    refused(design, call, "replace_module", name)


@pytest.mark.parametrize("text", [SYNC2, SYNC2_PARAM], ids=["plain", "a-parameter-not-named"])
def test_replace_module_that_writes_no_such_name_is_taken(tmp_path, text):
    design = design_with(tmp_path, rst_sync2=text)
    taken(design, lambda vet: u("u_slow")(vet).replace_module("rst_sync2", waiver=WHY), "replace_module")


# --- D25 --------------------------------------------------------------------------------------------

CELLS = {
    "the-cell": (
        "scan_cell",
        E.format(SCAN_PLAIN),
        {"enable_pin": "se_i", "connect": {"si_i": "en_i[0]"}, "unconnected": ["so_o"]},
        "scan_cell",
    ),
    "a-pin-of-connect": (
        "scan_cell",
        SCAN_PIN,
        {"enable_pin": "se_i", "connect": {"si_i": "en_i[0]"}, "unconnected": ["so_o"]},
        "si_i",
    ),
    "a-parameter-of-params": ("iso_bus", BUS_PARAM, {"params": {"EXTRA": 1}}, "EXTRA"),
}


@pytest.mark.parametrize("case", CELLS)
def test_insert_cell_on_net_with_a_name_of_one_configuration_is_refused(tmp_path, case):
    module, text, options, name = CELLS[case]
    design = design_with(tmp_path, **{module: text})
    vet = Vet(Session(design.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        cell(vet, module, **options)
    message = str(caught.value)
    assert message.startswith("insert_cell_on_net core"), message
    assert repr(name) in message and "configuration" in message, message
    assert [status for done, _, status in statuses(vet) if done == "insert_cell_on_net"] == []


def test_insert_cell_on_net_that_writes_no_such_name_is_taken(tmp_path):
    design = design_with(tmp_path, iso_bus=BUS_PARAM)
    taken(design, lambda vet: cell(vet, "iso_bus"), "insert_cell_on_net")


# --- D26 --------------------------------------------------------------------------------------------


def test_a_directive_around_the_whole_module_is_no_condition_for_its_parameter(tmp_path):
    design = design_with(tmp_path, rst_sync=E.format(RST_SYNC))
    taken(design, lambda vet: u("u_sync")(vet).set_param("STAGES", 3, 2, waiver=WHY), "set_param")


def test_an_include_guard_is_no_condition(tmp_path):
    guarded = "`ifndef SYNC2_SV\n`define SYNC2_SV\n" + SYNC2 + "`endif\n"
    design = design_with(tmp_path, rst_sync2=guarded)
    taken(design, lambda vet: u("u_slow")(vet).replace_module("rst_sync2", waiver=WHY), "replace_module")


def test_a_module_of_a_file_included_inside_a_directive_is_refused(tmp_path):
    design = design_with(tmp_path, rst_sync2='`ifdef E\n`include "sync2.svh"\n`endif\n')
    (design.root / "rtl" / "sync2.svh").write_bytes(SYNC2.encode())
    call = lambda vet: u("u_slow")(vet).replace_module("rst_sync2", waiver=WHY)  # noqa: E731
    refused(design, call, "replace_module", "rst_sync2")
