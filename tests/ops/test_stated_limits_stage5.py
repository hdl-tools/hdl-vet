"""Stated limits of the chapter on limits that had no test (#106, stage 5).

Each test shows that a limit of the chapter is still a limit. A test that fails means that the
limit is gone or is stated wrongly, and the chapter has to change with it. Measured on 2026-12-05.

L1  Partly undriven signals. `Instance.disconnect` of the pin that drives one bit of a bus
    leaves that bit with no driver, and the sign-off is ok, also when the module reads the bit.
    A splice that takes away the driver of one bit is ok with a waiver. (With Yosys and no
    waiver, such a splice of a bit that is read is "refuted": the proof sees the change.)
L2  A cell with a port that is not plain. `insert_cell_on_net` refuses a cell with an interface
    port, a cell with a non-ANSI port list and a cell whose port list comes from a macro.
L3  A net with two widths. `insert_cell_on_net` refuses a net whose width is not the same in
    every elaboration of the module.
L4  A type as a parameter value. `insert_cell_on_net` refuses a type in `params` for a type
    parameter of the cell. The message says that the parameter is no value parameter.
L5  A new instance in the same run. An operation on the instance that `insert_cell_on_net`
    wrote is refused for the rest of the run, also after the design is loaded again.
L6  Added files. A path that a script builds itself, such as `Path("x").resolve()`, starts from
    the current folder, also when a file of that name is next to the script. Only the relative
    path that `Vet.add_file` takes starts from the folder of the script.
L7  A width that is a text is not computed at the call. `add_wire` with `$clog2(N)` and `N` of
    1 is applied, and the sign-off fails on the range `[-1:0]`. A raw splice that writes
    `logic [N-2:0] w;` is not judged.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import VetError
from override_design import FILES, Design, statuses, with_enable
from vetkit import make_design

WHY = "the reviewer looked at it"
ISO = (
    "module iso_cell (input logic d_i, input logic iso_i, output logic q_o);\n"
    "  assign q_o = iso_i ? 1'b0 : d_i;\n"
    "endmodule\n"
)


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def iso(core, cell: str = "iso_cell", **more: object) -> None:
    core.insert_cell_on_net(
        "rst_sync_n",
        cell,
        name="u_iso",
        data_in="d_i",
        data_out="q_o",
        enable_pin="iso_i",
        enable="test_en_i",
        waiver=WHY,
        **more,
    )


# --- L1: partly undriven signals ------------------------------------------------------------------

LEAF = "module leaf (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
WRAP = (
    "module top (input logic [1:0] a, output logic [1:0] y, output logic z);\n"
    "  leaf u0 (.a(a[0]), .y(y[0]));\n"
    "  leaf u1 (.a(a[1]), .y(y[1]));\n"
    "  assign z = y[1];\n"
    "endmodule\n"
)
MID = (
    "module mid (input logic [1:0] a, output logic [1:0] y);\n  assign y[0] = a[0];\n  assign y[1] = a[1];\nendmodule\n"
)
TOP = "module top (input logic [1:0] a, output logic [1:0] y);\n  mid u (.a(a), .y(y));\nendmodule\n"


def test_a_disconnect_that_leaves_one_bit_undriven_signs_off(tmp_path):
    vet = Design(tmp_path / "design", {"leaf": LEAF, "top": WRAP}).vet()
    vet.module("top").instance("u1").disconnect("y", was="y[1]")
    result = vet.finish()
    assert result.ok, result.report()
    assert result.report() == "hdl-vet sign-off: ok\n"


def test_a_splice_that_leaves_one_bit_undriven_signs_off_with_a_waiver(tmp_path):
    design = Design(tmp_path / "design", {"mid": MID, "top": TOP})
    vet = design.vet()
    design.replace(vet, "mid", b"  assign y[1] = a[1];\n", b"", waiver=WHY)
    result = vet.finish()
    assert result.ok, result.report()
    assert [(r.module, r.status) for r in result.equivalence] == [("mid", "waived")]
    assert result.failed_checks == []


# --- L2: a cell with a port that is not plain -----------------------------------------------------

IFC = "interface bus_if;\n  logic v;\n  modport m (input v);\nendinterface\n"
NOT_PLAIN = {
    "if_cell": (
        {
            "bus_if": IFC,
            "if_cell": "module if_cell (input logic d_i, input logic iso_i, output logic q_o, bus_if.m b);\n"
            "  assign q_o = iso_i ? 1'b0 : d_i;\nendmodule\n",
        },
        "has an interface or ref port ('b')",
    ),
    "na_cell": (
        {
            "na_cell": "module na_cell (d_i, iso_i, q_o);\n"
            "  input logic d_i;\n  input logic iso_i;\n  output logic q_o;\n"
            "  assign q_o = iso_i ? 1'b0 : d_i;\nendmodule\n",
        },
        "has a non-ANSI port list, or one that comes from a macro",
    ),
    "mac_cell": (
        {
            "mac_cell": "`define PINS input logic d_i, input logic iso_i, output logic q_o\n"
            "module mac_cell (`PINS);\n  assign q_o = iso_i ? 1'b0 : d_i;\nendmodule\n",
        },
        "has a non-ANSI port list, or one that comes from a macro",
    ),
}


@pytest.mark.parametrize("cell", NOT_PLAIN)
def test_a_cell_with_a_port_that_is_not_plain_is_refused(tmp_path, cell):
    files, says = NOT_PLAIN[cell]
    vet = Design(tmp_path / "design", {**files, **FILES}).vet()
    assert vet.design.diagnostics() == []
    core = with_enable(vet)
    before = statuses(vet)
    with pytest.raises(VetError) as caught:
        iso(core, cell)
    message = str(caught.value)
    assert message.startswith(f"insert_cell_on_net core: the cell {cell!r} "), message
    assert says in message, message
    assert statuses(vet) == before


# --- L3: a net with two widths --------------------------------------------------------------------

BUS = (
    "module iso_bus #(parameter int W = 1) (input logic [W-1:0] d_i, input logic iso_i, output logic [W-1:0] q_o);\n"
    "  assign q_o = iso_i ? '0 : d_i;\nendmodule\n"
)
WIDE = (
    "module core #(parameter int W = 1) (input logic [W-1:0] a, output logic [W-1:0] y);\n"
    "  logic [W-1:0] n;\n  assign n = a;\n  assign y = n;\nendmodule\n"
)
TWO = (
    "module top (input logic [3:0] a, output logic [3:0] y, output logic [1:0] z);\n"
    "  core #(.W(4)) u_a (.a(a), .y(y));\n"
    "  core #(.W(2)) u_b (.a(a[1:0]), .y(z));\nendmodule\n"
)


def test_a_net_with_two_widths_is_refused(tmp_path):
    vet = Design(tmp_path / "design", {"iso_bus": BUS, "core": WIDE, "top": TWO}).vet()
    core = vet.module("core", instances=2)
    core.add_port("test_en_i", "input")
    before = statuses(vet)
    with pytest.raises(VetError) as caught:
        core.insert_cell_on_net(
            "n",
            "iso_bus",
            name="u_iso",
            data_in="d_i",
            data_out="q_o",
            enable_pin="iso_i",
            enable="test_en_i",
            params={"W": "W"},
            waiver=WHY,
        )
    message = str(caught.value)
    assert message.startswith("insert_cell_on_net core: "), message
    assert "not the same in every elaboration of the module" in message, message
    assert statuses(vet) == before


# --- L4: a type as a parameter value --------------------------------------------------------------

TYPED = (
    "module t_cell #(parameter type T = logic) (input logic d_i, input logic iso_i, output logic q_o);\n"
    "  T x;\n  assign x = d_i;\n  assign q_o = iso_i ? 1'b0 : x;\nendmodule\n"
)


@pytest.mark.parametrize("value", ["logic", "bit", "logic [0:0]"])
def test_a_type_as_a_parameter_value_is_refused(tmp_path, value):
    vet = Design(tmp_path / "design", {"t_cell": TYPED, **FILES}).vet()
    core = with_enable(vet)
    before = statuses(vet)
    with pytest.raises(VetError) as caught:
        iso(core, "t_cell", params={"T": value})
    message = str(caught.value)
    assert message.startswith("insert_cell_on_net core: "), message
    assert "'T', which is not an overridable value parameter" in message, message
    assert statuses(vet) == before


# --- L5: a new instance in the same run -----------------------------------------------------------

LATER = {
    "connect": lambda inst: inst.connect("iso_i", "rst_ni"),
    "disconnect": lambda inst: inst.disconnect("iso_i"),
    "set_param": lambda inst: inst.set_param("X", 1, waiver=WHY),
    "replace_module": lambda inst: inst.replace_module("iso_two", waiver=WHY),
}


@pytest.mark.parametrize("op", LATER)
@pytest.mark.parametrize("loaded_again", [False, True])
def test_an_operation_on_the_new_instance_is_refused(tmp_path, op, loaded_again):
    design = Design(tmp_path / "design", {"iso_cell": ISO, "iso_two": ISO.replace("iso_cell", "iso_two"), **FILES})
    vet = design.vet()
    iso(with_enable(vet))
    if loaded_again:
        vet.session.refresh()
    before = statuses(vet)
    with pytest.raises(VetError) as caught:
        LATER[op](vet.module("core").instance("u_iso"))
    message = str(caught.value)
    assert message == f"{op} core.u_iso: the instance is not elaborated under the top at a known path", message
    assert statuses(vet) == before


# --- L6: a path that a script builds --------------------------------------------------------------

CELL = b"module extra_cell (input logic clk);\nendmodule\n"
BROKEN = b"this is no module\n"  # it would stop the run if hdl-vet read it
BUILDS = 'from pathlib import Path\n\n\ndef apply(vet):\n    vet.add_file(Path("cells/cell.sv").resolve())\n'


def test_a_path_that_a_script_builds_starts_from_the_current_folder(tmp_path):
    """`cells/cell.sv` is under the current folder, and a broken file of that name is next to the script."""
    kit = make_design(tmp_path / "in")
    for folder, text in ((tmp_path / "cells", CELL), (tmp_path / "scripts" / "cells", BROKEN)):
        folder.mkdir(parents=True)
        (folder / "cell.sv").write_bytes(text)
    script = tmp_path / "scripts" / "add.py"
    script.write_bytes(BUILDS.encode())
    args = ["-m", "hdl_vet", "apply", "-f", str(kit.filelist), "--top", "top", "--dry-run", "-s", str(script)]
    env = dict(os.environ, PYTHONHASHSEED="0", PYTHONIOENCODING="utf-8")
    r = subprocess.run(
        [sys.executable, *args], capture_output=True, text=True, encoding="utf-8", env=env, cwd=tmp_path, check=False
    )
    want = "hdl-vet sign-off: FAILED\n  failed check: add_file cell.sv: none of its modules is instantiated\n"
    assert r.stderr == want, r.stderr


# --- L7: a width that is a text -------------------------------------------------------------------

NARROW = "module top #(parameter int N = 1) (input logic a, output logic y);\n  assign y = a;\nendmodule\n"


@pytest.fixture
def narrow(tmp_path: Path) -> Design:
    return Design(tmp_path / "design", {"top": NARROW})


def test_an_upward_range_is_applied_at_the_call_and_fails_at_the_sign_off(narrow):
    vet = narrow.vet()
    vet.module("top").add_wire("w2", width="$clog2(N)")
    assert statuses(vet) == [("add_wire", "top", "applied")]
    result = vet.finish()
    assert not result.ok
    (message,) = [str(c) for c in result.failed_checks]
    assert message.startswith("add_wire top w2: "), message
    assert "[-1:0]" in message, message


def test_a_raw_splice_with_an_upward_range_is_not_judged(narrow):
    vet = narrow.vet()
    narrow.replace(vet, "top", b"  assign y = a;\n", b"  logic [N-2:0] w;\n  assign y = a;\n", waiver=WHY)
    vet.expect("declaration-changed", "top", "w")  # a raw declaration needs an expectation since #123
    result = vet.finish()
    assert result.failed_checks == [], result.report()
    assert result.ok, result.report()
